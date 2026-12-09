# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-09T20:41:52+00:00

Tracking 4412 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**22 change(s), 14 actionable.**
- 🔧 `operation-added` AWS ec2: new operation DisableAwsOrganizationsFeature
- 🔧 `operation-added` AWS ec2: new operation DisableAwsOrganizationsManagement
- 🔧 `operation-added` AWS ec2: new operation EnableAwsOrganizationsFeature
- 🔧 `operation-added` AWS ec2: new operation EnableAwsOrganizationsManagement
- 🔧 `operation-added` AWS ec2: new operation GetAwsOrganizationsFeatureState
- 🔧 `operation-added` AWS lambda: new operation CreateLayer
- 🔧 `operation-added` AWS lambda: new operation DeleteLayer
- 🔧 `operation-added` AWS lambda: new operation GetLayer
- 🔧 `operation-added` AWS lambda: new operation UpdateLayer
- 🔧 `operation-changed` AWS lambda: operation ListLayers changed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.executeSqlReadOnly removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.start removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.stop removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.projects.instances.reconcileNetworking removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.delete removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.list removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.update removed
- · `release` go:github.com/aws/aws-sdk-go-v2/service/dynamodb: v1.74.5 → v1.75.0
- · `release` go:github.com/aws/aws-sdk-go-v2/service/s3: v1.117.2 → v1.118.0
- · `release` go:github.com/aws/aws-sdk-go-v2/service/sqs: v1.53.4 → v1.54.0
- · `release` pypi:boto3: 1.44.21 → 1.44.22
- · `release` pypi:botocore: 1.44.21 → 1.44.22

Sources that failed this run (3): maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out

Filed 10 backlog issue(s) labelled `upstream-drift`; 0 pending.
