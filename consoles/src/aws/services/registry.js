/* AWS lens service registry. One entry per service; `load` lazy-imports the service module
 * (its own chunk). A service module exports default {nav, routes} — see s3/index.jsx.
 * Services without a v4 module yet stay reachable through the classic (v3) console.
 * `icon` names Vyomi's own original tile (common/icons/aws.js) — no AWS Architecture Icons. */

export const CATEGORIES = ["Compute", "Storage", "Database", "Networking & Content Delivery", "Security, Identity, & Compliance", "Application Integration", "Machine Learning", "Management & Governance"];

export const SERVICES = [
  { id: "s3", icon: "s3", title: "S3", description: "Scalable storage in the cloud", category: "Storage", load: () => import("./s3/index.jsx") },
  { id: "dynamodb", icon: "dynamodb", title: "DynamoDB", description: "Managed NoSQL database", category: "Database", load: () => import("./dynamodb/index.jsx") },
  { id: "ec2", icon: "ec2", title: "EC2", description: "Virtual servers in the cloud", category: "Compute", load: () => import("./ec2/index.jsx") },
  { id: "ecr", icon: "ecr", title: "Elastic Container Registry", description: "Store, share and deploy container images", category: "Compute", load: () => import("./ecr/index.jsx") },
  { id: "imagebuilder", icon: "ec2", title: "EC2 Image Builder", description: "Automate the creation, management and deployment of machine images", category: "Compute", load: () => import("./imagebuilder/index.jsx") },
  { id: "eks", icon: "eks", title: "Elastic Kubernetes Service", description: "Run Kubernetes on a real control plane (k3s) with node groups, add-ons and access entries", category: "Compute", load: () => import("./eks/index.jsx") },
  { id: "lambda", icon: "lambda", title: "Lambda", description: "Run code without thinking about servers", category: "Compute", load: () => import("./lambda/index.jsx") },
  { id: "rds", icon: "rds", title: "RDS", description: "Managed relational database service", category: "Database", load: () => import("./rds/index.jsx") },
  { id: "vpc", icon: "vpc", title: "VPC", description: "Isolated cloud resources", category: "Networking & Content Delivery", load: () => import("./vpc/index.jsx") },
  { id: "networkmanager", icon: "vpc", title: "Network Manager", description: "Centrally manage your global network and transit gateways", category: "Networking & Content Delivery", load: () => import("./networkmanager/index.jsx") },
  { id: "apigateway", icon: "apigateway", title: "API Gateway", description: "Build, deploy, and manage APIs", category: "Networking & Content Delivery", load: () => import("./apigateway/index.jsx") },
  { id: "iam", icon: "iam", title: "IAM", description: "Manage access to AWS resources", category: "Security, Identity, & Compliance", load: () => import("./iam/index.jsx") },
  { id: "kms", icon: "kms", title: "Key Management Service", description: "Create and control encryption keys", category: "Security, Identity, & Compliance", load: () => import("./kms/index.jsx") },
  { id: "secretsmanager", icon: "secretsmanager", title: "Secrets Manager", description: "Store, manage, and retrieve secrets", category: "Security, Identity, & Compliance", load: () => import("./secretsmanager/index.jsx") },
  { id: "sqs", icon: "sqs", title: "Simple Queue Service", description: "Managed message queues", category: "Application Integration", load: () => import("./sqs/index.jsx") },
  { id: "sns", icon: "sns", title: "Simple Notification Service", description: "Pub/sub, SMS, email, and mobile push", category: "Application Integration", load: () => import("./sns/index.jsx") },
  { id: "eventbridge", icon: "eventbridge", title: "EventBridge", description: "Serverless event bus", category: "Application Integration", load: () => import("./eventbridge/index.jsx") },
  { id: "cloudwatch", icon: "cloudwatch", title: "CloudWatch", description: "Monitor resources and applications", category: "Management & Governance", load: () => import("./cloudwatch/index.jsx") },
  { id: "cloudformation", icon: "cloudformation", title: "CloudFormation", description: "Create and manage resources with templates", category: "Management & Governance", load: () => import("./cloudformation/index.jsx") },
  { id: "bedrock", icon: "bedrock", title: "Amazon Bedrock", description: "Build generative AI applications with foundation models, knowledge bases and agents", category: "Machine Learning", load: () => import("./bedrock/index.jsx") },
  { id: "kinesis", icon: "kinesis", title: "Kinesis", description: "Collect, process, and analyze real-time data streams", category: "Application Integration", load: () => import("./kinesis/index.jsx") },
  { id: "states", icon: "states", title: "Step Functions", description: "Coordinate distributed applications with visual workflows", category: "Application Integration", load: () => import("./states/index.jsx") },
  { id: "cost-explorer", icon: "costexplorer", title: "Cost Explorer", description: "Explore what your resources would cost, and what Vyomi saved", category: "Management & Governance", load: () => import("./cost-explorer/index.jsx") },
  { id: "tfstudio", icon: "cloudformation", title: "Infrastructure Studio", description: "Diagram your stack and export or import it as Terraform", category: "Management & Governance", load: () => import("./tfstudio/index.jsx") },
  { id: "ssm", icon: "ssm", title: "Systems Manager", description: "Visibility and control of your infrastructure", category: "Management & Governance", load: () => import("./ssm/index.jsx") },
  { id: "securityhub", icon: "iam", title: "Security Hub & GuardDuty", description: "Security findings, controls and threat detection", category: "Security, Identity, & Compliance", load: () => import("./securityhub/index.jsx") },
  { id: "config", icon: "ssm", title: "AWS Config", description: "Evaluate resource configuration against rules and conformance packs", category: "Management & Governance", load: () => import("./config/index.jsx") },
  { id: "acm", icon: "kms", title: "Certificate Manager", description: "Provision, manage and deploy public and private TLS certificates", category: "Security, Identity, & Compliance", load: () => import("./acm/index.jsx") },
  { id: "shield", icon: "iam", title: "Shield", description: "Managed DDoS protection: Shield Standard and Shield Advanced protections", category: "Security, Identity, & Compliance", load: () => import("./shield/index.jsx") },
  { id: "macie", icon: "iam", title: "Amazon Macie", description: "Discover sensitive data in S3 and review bucket security posture", category: "Security, Identity, & Compliance", load: () => import("./macie/index.jsx") },
  { id: "detective", icon: "iam", title: "Amazon Detective", description: "Investigate potential security issues from findings", category: "Security, Identity, & Compliance", load: () => import("./detective/index.jsx") },
  { id: "auditmanager", icon: "iam", title: "AWS Audit Manager", description: "Continuously collect evidence to audit your AWS usage", category: "Security, Identity, & Compliance", load: () => import("./auditmanager/index.jsx") },
  { id: "signer", icon: "kms", title: "AWS Signer", description: "Code signing for your artifacts", category: "Security, Identity, & Compliance", load: () => import("./signer/index.jsx") },
  { id: "verifiedpermissions", icon: "iam", title: "Verified Permissions", description: "Fine-grained authorization with Cedar policy stores", category: "Security, Identity, & Compliance", load: () => import("./verifiedpermissions/index.jsx") },
  { id: "securitylake", icon: "iam", title: "Security Lake", description: "Centralize security data in OCSF format in your own data lake", category: "Security, Identity, & Compliance", load: () => import("./securitylake/index.jsx") },
  { id: "fms", icon: "iam", title: "Firewall Manager", description: "Centrally configure and manage firewall rules across your accounts", category: "Security, Identity, & Compliance", load: () => import("./fms/index.jsx") },
  { id: "wafv2", icon: "iam", title: "WAF", description: "Protect web applications and APIs with web ACLs, rule groups, managed rules and IP sets", category: "Security, Identity, & Compliance", load: () => import("./wafv2/index.jsx") },
  { id: "securityir", icon: "iam", title: "Security Incident Response", description: "Prepare for, respond to and recover from security events with cases and memberships", category: "Security, Identity, & Compliance", load: () => import("./securityir/index.jsx") },
  { id: "backup", icon: "ssm", title: "AWS Backup", description: "Centralized backup across AWS services", category: "Storage", load: () => import("./backup/index.jsx") },
];

export const byId = Object.fromEntries(SERVICES.map((s) => [s.id, s]));

/** Classic (v3) console deep link, used until a service has its v4 module. */
