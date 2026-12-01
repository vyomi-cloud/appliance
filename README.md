# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-01T17:37:14+00:00

Tracking 4363 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**43 change(s), 29 actionable.**
- 🔧 `operation-added` AWS iam: new operation CreateWorkloadIdentityProvider
- 🔧 `operation-added` AWS iam: new operation CreateWorkloadIdentityProviderOutboundSigner
- 🔧 `operation-added` AWS iam: new operation CreateWorkloadIdentityTemplate
- 🔧 `operation-added` AWS iam: new operation DeleteWorkloadIdentityProvider
- 🔧 `operation-added` AWS iam: new operation DeleteWorkloadIdentityProviderOutboundSigner
- 🔧 `operation-added` AWS iam: new operation DeleteWorkloadIdentityProviderResourcePolicy
- 🔧 `operation-added` AWS iam: new operation DeleteWorkloadIdentityTemplate
- 🔧 `operation-added` AWS iam: new operation DeleteWorkloadIdentityTemplateAttestationPolicy
- 🔧 `operation-added` AWS iam: new operation DisableOrganizationLevelResources
- 🔧 `operation-added` AWS iam: new operation DisableWorkloadIdentityProviderOutboundSigner
- 🔧 `operation-added` AWS iam: new operation EnableOrganizationLevelResources
- 🔧 `operation-added` AWS iam: new operation EnableWorkloadIdentityProviderOutboundSigner
- 🔧 `operation-added` AWS iam: new operation GetWorkloadIdentityProvider
- 🔧 `operation-added` AWS iam: new operation GetWorkloadIdentityProviderDeletionStatus
- 🔧 `operation-added` AWS iam: new operation GetWorkloadIdentityProviderResourcePolicy
- 🔧 `operation-added` AWS iam: new operation GetWorkloadIdentityTemplate
- 🔧 `operation-added` AWS iam: new operation GetWorkloadIdentityTemplateAttestationPolicy
- 🔧 `operation-added` AWS iam: new operation ListWorkloadIdentityProviderOutboundSigners
- 🔧 `operation-added` AWS iam: new operation ListWorkloadIdentityProviderTags
- 🔧 `operation-added` AWS iam: new operation ListWorkloadIdentityProviders
- 🔧 `operation-added` AWS iam: new operation ListWorkloadIdentityTemplateTags
- 🔧 `operation-added` AWS iam: new operation ListWorkloadIdentityTemplates
- 🔧 `operation-added` AWS iam: new operation PutWorkloadIdentityProviderResourcePolicy
- 🔧 `operation-added` AWS iam: new operation PutWorkloadIdentityTemplateAttestationPolicy
- 🔧 `operation-added` AWS iam: new operation TagWorkloadIdentityProvider
- 🔧 `operation-added` AWS iam: new operation TagWorkloadIdentityTemplate
- 🔧 `operation-added` AWS iam: new operation UntagWorkloadIdentityProvider
- 🔧 `operation-added` AWS iam: new operation UntagWorkloadIdentityTemplate
- 🔧 `operation-added` AWS iam: new operation UpdateWorkloadIdentityProviderOutboundSigner
- · `announcement` AWS Agent Registry now includes fleet view for centralized agent governance ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-agent-registry-fleet-view-governance/))
- · `announcement` Amazon Bedrock AgentCore now brings third-party guardrails to AgentCore policy ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/agentcore-policy-3-p-guardrails/))
- · `announcement` Amazon Bedrock AgentCore runtime now supports Strands Box  ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/agentcore-runtime-strands-box/))
- · `announcement` Amazon CloudWatch Omni now includes agent experiments, agent cost, and SLOs ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/cloudwatch-omni-agent-observability-v2/))
- · `announcement` Amazon EKS announces support for agent and workload identity (Preview) ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/eks-supports-iam-for-agents-preview/))
- · `announcement` Amazon Redshift Serverless now lets you run SQL within seconds with no setup ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/redshift-serverless-express-configuration/))
- · `announcement` Amazon Redshift extension for DuckDB brings warehouse scale to local SQL ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/amazon-redshift-duckdb-extension/))
- · `announcement` Claude Managed Agents for Amazon Bedrock is now available in preview   ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/claude-managed-agents-amazon-bedrock-preview/))
- · `announcement` Daybreak Red: GPT-6 Cyber and Daybreak Blue: GPT-6 Sol & GPT-6 Luna from OpenAI are now available on Amazon Bedrock ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/openai-daybreak-red-6-cyber-blue-6-sol-luna-on-amazon-bedrock/))
- · `announcement` Introducing memory-optimized Amazon EC2 X9g and X9gd instances ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/memory-optimized-ec2-x9g-x9gd-instances/))
- · `announcement` Introducing storage-optimized Amazon EC2 I9g and I9ge instances ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/amazon-ec2-i9g-and-i9ge-instances/))
- · `release` cli:aws: 2.43.0 → 2.43.1
- · `release` pypi:boto3: 1.44.16 → 1.44.17
- · `release` pypi:botocore: 1.44.16 → 1.44.17

Filed 29 backlog issue(s) labelled `upstream-drift`; 0 pending.
