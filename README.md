# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-16T20:52:42+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**12 change(s), 8 actionable.**
- 🔧 `operation-added` AWS ec2: new operation ModifySecurityGroupAttribute
- 🔧 `operation-added` AWS ec2: new operation ResetSecurityGroupAttribute
- 🔧 `operation-changed` AWS ec2: operation CreateSecurityGroup changed
- 🔧 `operation-added` AWS lambda: new operation CancelDurableExecutionJob
- 🔧 `operation-added` AWS lambda: new operation GetDurableExecutionJob
- 🔧 `operation-added` AWS lambda: new operation ListDurableExecutionJobs
- 🔧 `operation-added` AWS lambda: new operation StopDurableExecutionsByFunction
- 🔧 `operation-changed` AWS logs: operation PutSubscriptionFilter changed
- · `announcement` AWS IAM Identity Center now supports multiple external identity providers ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/iam-identity-center-multiple-idps/))
- · `spec-commit` Azure compute: Adds metadata based on ARM feedback (#48786) ([link](https://github.com/Azure/azure-rest-api-specs/commit/375dc925d90cc8f0d7fe2edbd3c5f12600952b39))
- · `release` pypi:boto3: 1.45.1 → 1.45.2
- · `release` pypi:botocore: 1.45.1 → 1.45.2

Sources that failed this run (2): maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out

Filed 8 backlog issue(s) labelled `upstream-drift`; 0 pending.
