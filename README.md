# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T09:42:08+00:00

Tracking 4412 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**19 change(s), 0 actionable.**
- · `spec-commit` Azure apimanagement: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure apimanagement: Enable `@azure-tools/typespec-azure-resource-manager/no-repeated-path-info` linter rule (#48639) ([link](https://github.com/Azure/azure-rest-api-specs/commit/53d67c29f249077d7451a92bb75fd6da122fd778))
- · `spec-commit` Azure app: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure authorization: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure authorization: Enable `@azure-tools/typespec-azure-resource-manager/no-repeated-path-info` linter rule (#48639) ([link](https://github.com/Azure/azure-rest-api-specs/commit/53d67c29f249077d7451a92bb75fd6da122fd778))
- · `spec-commit` Azure cognitiveservices: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure compute: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure cosmos-db: Enable `@azure-tools/typespec-azure-resource-manager/no-repeated-path-info` linter rule (#48639) ([link](https://github.com/Azure/azure-rest-api-specs/commit/53d67c29f249077d7451a92bb75fd6da122fd778))
- · `spec-commit` Azure monitor: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure network: Enable `@azure-tools/typespec-azure-resource-manager/use-scope-path-standard-name`  linter rule (#48637) ([link](https://github.com/Azure/azure-rest-api-specs/commit/422cffa14d5b461ffc3c16ff978ca6150211b79a))
- · `spec-commit` Azure operationalinsights: Enable `@azure-tools/typespec-azure-resource-manager/no-repeated-path-info` linter rule (#48639) ([link](https://github.com/Azure/azure-rest-api-specs/commit/53d67c29f249077d7451a92bb75fd6da122fd778))
- · `spec-commit` Azure resources: Enable `@azure-tools/typespec-azure-resource-manager/no-repeated-path-info` linter rule (#48639) ([link](https://github.com/Azure/azure-rest-api-specs/commit/53d67c29f249077d7451a92bb75fd6da122fd778))
- · `spec-commit` Azure servicebus: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure sql: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure sql: Enable `@azure-tools/typespec-azure-resource-manager/no-repeated-path-info` linter rule (#48639) ([link](https://github.com/Azure/azure-rest-api-specs/commit/53d67c29f249077d7451a92bb75fd6da122fd778))
- · `spec-commit` Azure storage: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure storage: Enable `@azure-tools/typespec-azure-resource-manager/no-repeated-path-info` linter rule (#48639) ([link](https://github.com/Azure/azure-rest-api-specs/commit/53d67c29f249077d7451a92bb75fd6da122fd778))
- · `spec-commit` Azure web: Enable `@azure-tools/typespec-azure-resource-manager/no-empty-post-response` linter rule (#48627) ([link](https://github.com/Azure/azure-rest-api-specs/commit/a260d3c14e4d2821c9369849e55b914aed50a7a0))
- · `spec-commit` Azure web: Enable `@azure-tools/typespec-azure-resource-manager/no-repeated-path-info` linter rule (#48639) ([link](https://github.com/Azure/azure-rest-api-specs/commit/53d67c29f249077d7451a92bb75fd6da122fd778))

Sources that failed this run (7): maven/software.amazon.awssdk:s3: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
