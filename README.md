# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-11-30T07:36:15+00:00

Tracking 4333 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**9 change(s), 0 actionable.**
- · `announcement` AWS CloudFormation and CDK expand AWS-managed proactive controls for data protection and business continuity ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/cloudformation-cdk-proactive-controls/))
- · `announcement` AWS expands system tables to 20 AWS services and adds analytics visualizations ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-expands-system-tables-20-services/))
- · `announcement` Amazon Bedrock AgentCore Runtime adds x86 support ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/agentcore-runtime-x86-support/))
- · `announcement` Amazon SageMaker Unified Studio introduces system tables for domain resources and user profiles ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/sagemaker-unified-studio-system-tables/))
- · `announcement` Announcing Amazon EC2 M9i instances (Preview)  ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/ec2-m9i-instances-preview/))
- · `announcement` Announcing new Amazon EC2 compute optimized C9a instances (Preview)   ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/ec2-c9a-instances-preview/))
- · `release` cli:aws: 2.42.6 → 2.42.7
- · `release` pypi:boto3: 1.44.14 → 1.44.15
- · `release` pypi:botocore: 1.44.14 → 1.44.15

Sources that failed this run (5): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
