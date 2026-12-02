# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-02T18:37:47+00:00

Tracking 4388 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**37 change(s), 34 actionable.**
- 🔧 `operation-added` AWS rds: new operation AddDBClusterToDBClusterGroup
- 🔧 `operation-added` AWS rds: new operation CreateBranch
- 🔧 `operation-added` AWS rds: new operation CreateDBClusterGroup
- 🔧 `operation-added` AWS rds: new operation CreateDBClusterGroupSnapshot
- 🔧 `operation-added` AWS rds: new operation CreateDataGroup
- 🔧 `operation-added` AWS rds: new operation DeleteBranch
- 🔧 `operation-added` AWS rds: new operation DeleteDBClusterGroup
- 🔧 `operation-added` AWS rds: new operation DeleteDBClusterGroupAutomatedBackup
- 🔧 `operation-added` AWS rds: new operation DeleteDBClusterGroupSnapshot
- 🔧 `operation-added` AWS rds: new operation DeleteDataGroup
- 🔧 `operation-added` AWS rds: new operation DescribeBranches
- 🔧 `operation-added` AWS rds: new operation DescribeDBClusterGroupAutomatedBackupMembers
- 🔧 `operation-added` AWS rds: new operation DescribeDBClusterGroupAutomatedBackups
- 🔧 `operation-added` AWS rds: new operation DescribeDBClusterGroupSnapshots
- 🔧 `operation-added` AWS rds: new operation DescribeDBClusterGroups
- 🔧 `operation-added` AWS rds: new operation DescribeDBClusterSnapshotDataGroups
- 🔧 `operation-added` AWS rds: new operation DescribeDataGroupRestoreWindows
- 🔧 `operation-added` AWS rds: new operation DescribeDataGroups
- 🔧 `operation-added` AWS rds: new operation ModifyDBClusterGroup
- 🔧 `operation-added` AWS rds: new operation ModifyDataGroup
- 🔧 `operation-added` AWS rds: new operation MoveDataGroup
- 🔧 `operation-added` AWS rds: new operation RemoveDBClusterFromDBClusterGroup
- 🔧 `operation-added` AWS rds: new operation RestoreDBClusterGroupFromSnapshot
- 🔧 `operation-added` AWS rds: new operation RestoreDBClusterGroupToPointInTime
- 🔧 `operation-added` AWS rds: new operation ResyncIntegration
- 🔧 `operation-changed` AWS rds: operation CreateCustomDBEngineVersion changed
- 🔧 `operation-changed` AWS rds: operation CreateIntegration changed
- 🔧 `operation-changed` AWS rds: operation DeleteCustomDBEngineVersion changed
- 🔧 `operation-changed` AWS rds: operation DeleteIntegration changed
- 🔧 `operation-changed` AWS rds: operation ModifyCustomDBEngineVersion changed
- 🔧 `operation-changed` AWS rds: operation ModifyDBCluster changed
- 🔧 `operation-changed` AWS rds: operation ModifyIntegration changed
- 🔧 `operation-changed` AWS rds: operation RestoreDBClusterFromSnapshot changed
- 🔧 `operation-changed` AWS rds: operation RestoreDBClusterToPointInTime changed
- · `announcement` [In preview] Public Preview: Shared capacity in Azure Virtual Network routing appliance  ([link](https://azure.microsoft.com/updates?id=582395))
- · `release` pypi:boto3: 1.44.17 → 1.44.18
- · `release` pypi:botocore: 1.44.17 → 1.44.18

Filed 33 backlog issue(s) labelled `upstream-drift`; 0 pending.
