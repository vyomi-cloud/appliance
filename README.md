# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-05T01:39:17+00:00

Tracking 4397 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**9 change(s), 9 actionable.**
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.create
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.delete
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.get
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.list
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.patch
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.restore
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.operations.cancel
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.operations.get
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.operations.list

Sources that failed this run (6): pypi/google-cloud-pubsub: <urlopen error _ssl.c:994: The handshake operation timed out>; pypi/azure-mgmt-loganalytics: <urlopen error _ssl.c:994: The handshake operation timed out>; maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: The read operation timed out

Filed 9 backlog issue(s) labelled `upstream-drift`; 0 pending.
