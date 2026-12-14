# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-14T05:51:24+00:00

Tracking 4415 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**17 change(s), 3 actionable.**
- 🔧 `spec-commit` Azure appconfiguration: [java] add sdk breaking changes into sdk-suppressions (#48897) ([link](https://github.com/Azure/azure-rest-api-specs/commit/9996ffa6a62e665a11e5acb40beee696ab46c5b5))
- 🔧 `spec-commit` Azure cognitiveservices: [java] add sdk breaking changes into sdk-suppressions (#48897) ([link](https://github.com/Azure/azure-rest-api-specs/commit/9996ffa6a62e665a11e5acb40beee696ab46c5b5))
- 🔧 `spec-commit` Azure sql: [java] add sdk breaking changes into sdk-suppressions (#48897) ([link](https://github.com/Azure/azure-rest-api-specs/commit/9996ffa6a62e665a11e5acb40beee696ab46c5b5))
- · `spec-commit` Azure apimanagement: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure app: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure authorization: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure cognitiveservices: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure compute: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure cosmos-db: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure dns: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure keyvault: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure monitor: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure network: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure resources: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure servicebus: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure storage: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))
- · `spec-commit` Azure web: Enable `@azure-tools/typespec-azure-resource-manager/use-standard-error` linter rule (#48636) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b021981cc8d11f21bfef32628cb4a3f74e147565))

Sources that failed this run (3): maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out

Filed 3 backlog issue(s) labelled `upstream-drift`; 0 pending.
