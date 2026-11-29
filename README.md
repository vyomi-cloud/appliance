# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-11-29T23:36:00+00:00

Tracking 4333 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**57 change(s), 36 actionable.**
- 🔧 `operation-added` AWS ec2: new operation AcceptTransitGatewaySseConnectAttachment
- 🔧 `operation-added` AWS ec2: new operation CreateSecondaryNetworkAcl
- 🔧 `operation-added` AWS ec2: new operation CreateSecondaryNetworkAclAssociation
- 🔧 `operation-added` AWS ec2: new operation CreateSecondaryNetworkAclEntries
- 🔧 `operation-added` AWS ec2: new operation CreateVirtualEdgeNetworkGateway
- 🔧 `operation-added` AWS ec2: new operation CreateVirtualEdgeNetworkGatewayAllowedAdvertisement
- 🔧 `operation-added` AWS ec2: new operation CreateVirtualEdgeNetworkGatewayRouteTable
- 🔧 `operation-added` AWS ec2: new operation CreateVirtualEdgeNetworkGatewayRouteTableAssociation
- 🔧 `operation-added` AWS ec2: new operation CreateVirtualEdgeNetworkGatewayRoutes
- 🔧 `operation-added` AWS ec2: new operation CreateVirtualEdgeNetworkRouteServerPeer
- 🔧 `operation-added` AWS ec2: new operation DeleteSecondaryNetworkAcl
- 🔧 `operation-added` AWS ec2: new operation DeleteSecondaryNetworkAclAssociation
- 🔧 `operation-added` AWS ec2: new operation DeleteSecondaryNetworkAclEntries
- 🔧 `operation-added` AWS ec2: new operation DeleteVirtualEdgeNetworkGateway
- 🔧 `operation-added` AWS ec2: new operation DeleteVirtualEdgeNetworkGatewayAllowedAdvertisement
- 🔧 `operation-added` AWS ec2: new operation DeleteVirtualEdgeNetworkGatewayRouteTable
- 🔧 `operation-added` AWS ec2: new operation DeleteVirtualEdgeNetworkGatewayRouteTableAssociation
- 🔧 `operation-added` AWS ec2: new operation DeleteVirtualEdgeNetworkGatewayRoutes
- 🔧 `operation-added` AWS ec2: new operation DeleteVirtualEdgeNetworkRouteServerPeer
- 🔧 `operation-added` AWS ec2: new operation DescribeSecondaryNetworkAclAssociations
- 🔧 `operation-added` AWS ec2: new operation DescribeSecondaryNetworkAclEntries
- 🔧 `operation-added` AWS ec2: new operation DescribeSecondaryNetworkAcls
- 🔧 `operation-added` AWS ec2: new operation DescribeVirtualEdgeNetworkGatewayAllowedAdvertisements
- 🔧 `operation-added` AWS ec2: new operation DescribeVirtualEdgeNetworkGatewayRouteTableAssociations
- 🔧 `operation-added` AWS ec2: new operation DescribeVirtualEdgeNetworkGatewayRouteTableFib
- 🔧 `operation-added` AWS ec2: new operation DescribeVirtualEdgeNetworkGatewayRouteTableRib
- 🔧 `operation-added` AWS ec2: new operation DescribeVirtualEdgeNetworkGatewayRouteTables
- 🔧 `operation-added` AWS ec2: new operation DescribeVirtualEdgeNetworkGatewayRoutes
- 🔧 `operation-added` AWS ec2: new operation DescribeVirtualEdgeNetworkGateways
- 🔧 `operation-added` AWS ec2: new operation DescribeVirtualEdgeNetworkRouteServerPeers
- 🔧 `operation-added` AWS ec2: new operation RejectTransitGatewaySseConnectAttachment
- 🔧 `operation-changed` AWS ec2: operation CreateSecondaryNetwork changed
- 🔧 `operation-changed` AWS ec2: operation CreateSecondarySubnet changed
- 🔧 `operation-added` AWS s3: new operation GetBucketDefaultStorageClass
- 🔧 `operation-added` AWS s3: new operation GetPart
- 🔧 `operation-added` AWS s3: new operation PutBucketDefaultStorageClass
- · `announcement` AWS Backup now protects on-premises and self-managed workloads ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-backup-on-premises-self-managed-workloads/))
- · `announcement` AWS Glue 6.1 delivers up to 40% lower costs with built-in lineage, system tables, and improved Iceberg materialized views ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-glue-61-lower-costs-lineage-iceberg/))
- · `announcement` AWS Glue Data Catalog now supports automatic metadata ingestion, annotation, and semantic search for your datasets ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-glue-data-catalog-semantic-search/))
- · `announcement` AWS Systems Manager Cloud Extensions is now generally available ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/systems-manager-cloud-extensions-ga/))
- · `announcement` AWS Transform for mainframe introduces a modernization build agent (preview) ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-transform-mainframe-build-agent/))
- · `announcement` AWS announces gated preview of Amazon EC2 at the edge ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/announces-amazon-ec2-at-the-edge-preview/))
- · `announcement` AWS announces the public preview of AWS IAM Credential Broker ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-iam-credential-broker-preview/))
- · `announcement` AWS simplifies trusted identity propagation (TIP) and extends it to IAM federation across analytics and storage  ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-simplifies-tip-iam-for-analytics-and-storage))
- · `announcement` AWS simplifies trusted identity propagation (TIP) and extends it to IAM federation across analytics and storage  ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-simplifies-tip-iam-analytics-and-storage/))
- · `announcement` Amazon EMR introduces system tables for observability, auditing, and usage analytics ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-emr-system-tables/))
- · `announcement` Amazon S3 Metadata removes the monthly fee for live inventory tables ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-s3-metadata-removes-monthly-fee-live-inventory-tables/))
- · `announcement` Amazon S3 Storage Lens now supports metrics for S3 Tables ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-s3-storage-lens-supports-s3-tables-metrics/))
- · `announcement` Amazon S3 Tables now support writing rows directly into Apache Iceberg tables at up to 80% lower cost ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-s3-tables-direct-streaming-ingestion/))
- · `announcement` Amazon S3 now supports reading parts of multipart uploads in progress ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-s3-supports-reading-parts-multipart-uploads/))
- · `announcement` Amazon S3 now supports setting S3 Intelligent-Tiering as the default storage class ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-s3-intelligent-tiering-default-storage-class/))
- · `announcement` Amazon Virtual Private Cloud (Amazon VPC) SSE connect helps secure network access ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-vpc-sse-connect-ga/))
- · `announcement` Amazon WorkSpaces now lets people and AI agents collaborate side by side, securely, from first login (Preview) ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-workspaces-agentic-preview/))
- · `announcement` Observations in Amazon CloudWatch for proactive incident detection (Preview) ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-cloudwatch-observations-preview/))
- · `release` go:github.com/aws/aws-sdk-go-v2/service/s3: v1.116.2 → v1.117.0
- · `release` pypi:boto3: 1.44.13 → 1.44.14
- · `release` pypi:botocore: 1.44.13 → 1.44.14

Sources that failed this run (1): maven/com.google.cloud:google-cloud-storage: The read operation timed out

Filed 36 backlog issue(s) labelled `upstream-drift`; 0 pending.
