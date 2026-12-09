# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-09T21:42:07+00:00

Tracking 4413 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**32 change(s), 9 actionable.**
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.delete
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.list
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.update
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.executeSqlReadOnly
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.start
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.stop
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.projects.instances.reconcileNetworking
- 🔧 `lifecycle` Google Kubernetes Engine: No channel (deprecated) (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- 🔧 `lifecycle` Google Kubernetes Engine: Security (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.create removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.delete removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.get removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.list removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.patch removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.undelete removed
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Change (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Extended channel (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Rapid channel (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Regular channel (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Security (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))
- · `announcement` Google Kubernetes Engine: Stable channel (December 08, 2026) ([link](https://docs.cloud.google.com/release-notes#December_08_2026))

Sources that failed this run (4): pypi/boto3: <urlopen error _ssl.c:994: The handshake operation timed out>; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out

Filed 2 backlog issue(s) labelled `upstream-drift`; 0 pending.
