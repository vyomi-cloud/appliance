# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-14T06:51:21+00:00

Tracking 4422 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**20 change(s), 10 actionable.**
- 🔧 `spec-commit` Azure appconfiguration: [java] add sdk breaking changes into sdk-suppressions (#48897) ([link](https://github.com/Azure/azure-rest-api-specs/commit/9996ffa6a62e665a11e5acb40beee696ab46c5b5))
- 🔧 `spec-commit` Azure cognitiveservices: [java] add sdk breaking changes into sdk-suppressions (#48897) ([link](https://github.com/Azure/azure-rest-api-specs/commit/9996ffa6a62e665a11e5acb40beee696ab46c5b5))
- 🔧 `spec-commit` Azure sql: [java] add sdk breaking changes into sdk-suppressions (#48897) ([link](https://github.com/Azure/azure-rest-api-specs/commit/9996ffa6a62e665a11e5acb40beee696ab46c5b5))
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.delete
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.list
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.update
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.executeSqlReadOnly
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.start
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.stop
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.projects.instances.reconcileNetworking
- · `spec-commit` Azure apimanagement: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure cognitiveservices: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure compute: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure cosmos-db: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure monitor: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure network: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure operationalinsights: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure resources: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure sql: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))
- · `spec-commit` Azure web: Enable `@azure-tools/typespec-client-generator-core/no-repeated-client-name` linter rule (#48723) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cf17dcaac5ea8c39a038105a56cf91e115f06c4c))

Sources that failed this run (3): maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
