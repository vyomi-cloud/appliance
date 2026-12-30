# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-30T20:11:05+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**6 change(s), 0 actionable.**
- · `spec-commit` Azure apimanagement: Enable lro-response-mismatch and suppress existing violations (#49324) ([link](https://github.com/Azure/azure-rest-api-specs/commit/65a17d5cc0a7520ea71de4c54c609d1deb3d43ec))
- · `spec-commit` Azure compute: Enable lro-response-mismatch and suppress existing violations (#49324) ([link](https://github.com/Azure/azure-rest-api-specs/commit/65a17d5cc0a7520ea71de4c54c609d1deb3d43ec))
- · `spec-commit` Azure keyvault: Enable lro-response-mismatch and suppress existing violations (#49324) ([link](https://github.com/Azure/azure-rest-api-specs/commit/65a17d5cc0a7520ea71de4c54c609d1deb3d43ec))
- · `spec-commit` Azure operationalinsights: Enable lro-response-mismatch and suppress existing violations (#49324) ([link](https://github.com/Azure/azure-rest-api-specs/commit/65a17d5cc0a7520ea71de4c54c609d1deb3d43ec))
- · `spec-commit` Azure sql: Enable lro-response-mismatch and suppress existing violations (#49324) ([link](https://github.com/Azure/azure-rest-api-specs/commit/65a17d5cc0a7520ea71de4c54c609d1deb3d43ec))
- · `release` go:github.com/aws/aws-sdk-go-v2/service/s3: v1.119.5 → v1.119.6

Sources that failed this run (1): maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
