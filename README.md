# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-01T03:36:46+00:00

Tracking 4334 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**8 change(s), 5 actionable.**
- 🔧 `operation-added` AWS ec2: new operation FailoverVolumes
- 🔧 `operation-changed` AWS ec2: operation AttachVolume changed
- 🔧 `operation-changed` AWS ec2: operation CreateVolume changed
- 🔧 `operation-changed` AWS ec2: operation DetachVolume changed
- 🔧 `operation-changed` AWS ec2: operation ModifyVolume changed
- · `release` cli:aws: 2.43.0-credsd-preview → 2.43.0
- · `release` pypi:boto3: 1.44.15 → 1.44.16
- · `release` pypi:botocore: 1.44.15 → 1.44.16

Sources that failed this run (4): maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: HTTP Error 403: Forbidden

Filed 5 backlog issue(s) labelled `upstream-drift`; 0 pending.
