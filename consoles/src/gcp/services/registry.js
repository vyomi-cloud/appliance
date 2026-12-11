/* GCP lens product registry. One entry per product Vyomi simulates; `load` lazy-imports
 * the product's v4 module ({nav, routes}, see storage/index.jsx). Products without a v4
 * module yet render an honest NotSimulated panel linking to the classic (v3) console. */
/* Material outline icons (Google's open-source Material Symbols set, Apache-2.0) — no Google Cloud product icons. */
import BucketIcon from "@mui/icons-material/esm/Inventory2Outlined.js";
import ComputeIcon from "@mui/icons-material/esm/MemoryOutlined.js";
import ClusterIcon from "@mui/icons-material/esm/HubOutlined.js";
import SqlIcon from "@mui/icons-material/esm/StorageOutlined.js";
import DocumentIcon from "@mui/icons-material/esm/DescriptionOutlined.js";
import NetworkIcon from "@mui/icons-material/esm/LanOutlined.js";
import RunIcon from "@mui/icons-material/esm/DirectionsRunOutlined.js";
import FunctionsIcon from "@mui/icons-material/esm/FunctionsOutlined.js";
import MessageIcon from "@mui/icons-material/esm/MessageOutlined.js";
import ScheduleIcon from "@mui/icons-material/esm/ScheduleOutlined.js";
import EventarcIcon from "@mui/icons-material/esm/BoltOutlined.js";
import ApiGatewayIcon from "@mui/icons-material/esm/ApiOutlined.js";
import SecretIcon from "@mui/icons-material/esm/PasswordOutlined.js";
import KeyIcon from "@mui/icons-material/esm/VpnKeyOutlined.js";
import IamIcon from "@mui/icons-material/esm/AdminPanelSettingsOutlined.js";
import ResourceManagerIcon from "@mui/icons-material/esm/AccountTreeOutlined.js";
import ArtifactIcon from "@mui/icons-material/esm/ViewInArOutlined.js";
import ChartIcon from "@mui/icons-material/esm/BarChartOutlined.js";
import LogIcon from "@mui/icons-material/esm/ArticleOutlined.js";
import MemorystoreIcon from "@mui/icons-material/esm/CachedOutlined.js";
import AiIcon from "@mui/icons-material/esm/AutoAwesomeOutlined.js";

export const CATEGORIES = ["Compute", "Storage", "Databases", "Networking", "Serverless", "Integration Services", "Security", "Management", "CI/CD", "Observability", "AI and Machine Learning"];

export const PRODUCTS = [
  { id: "storage", title: "Cloud Storage", description: "Object storage for companies of all sizes", category: "Storage", icon: BucketIcon, load: () => import("./storage/index.jsx") },
  { id: "compute", title: "Compute Engine", description: "VMs, GPUs, TPUs, disks", category: "Compute", icon: ComputeIcon, load: () => import("./compute/index.jsx") },
  { id: "kubernetes", title: "Kubernetes Engine", description: "Managed Kubernetes clusters", category: "Compute", icon: ClusterIcon, load: () => import("./kubernetes/index.jsx") },
  { id: "sql", title: "Cloud SQL", description: "Managed MySQL, PostgreSQL, SQL Server", category: "Databases", icon: SqlIcon, load: () => import("./sql/index.jsx") },
  { id: "firestore", title: "Firestore", description: "Serverless NoSQL document database", category: "Databases", icon: DocumentIcon, load: () => import("./firestore/index.jsx") },
  { id: "datastore", title: "Datastore", description: "Firestore in Datastore mode: entities, GQL and composite indexes", category: "Databases", icon: DocumentIcon, load: () => import("./firestore/datastore.jsx") },
  { id: "marketplace", title: "Marketplace", description: "Vyomi SaaS spaces catalog and subscriptions", category: "Management", icon: ChartIcon, load: () => import("./hub/index.jsx") },
  { id: "cloud-hub", title: "Cloud Hub", description: "Real resource, incident and activity aggregate", category: "Management", icon: ChartIcon, load: () => import("./hub/index.jsx") },
  { id: "memorystore", title: "Memorystore", description: "Fully managed Redis for caching and real-time data", category: "Databases", icon: MemorystoreIcon, load: () => import("./memorystore/index.jsx") },
  { id: "networking", title: "VPC network", description: "Networks, subnets, firewall rules", category: "Networking", icon: NetworkIcon, load: () => import("./networking/index.jsx") },
  { id: "run", title: "Cloud Run", description: "Fully managed container platform", category: "Serverless", icon: RunIcon, load: () => import("./run/index.jsx") },
  { id: "functions", title: "Cloud Functions", description: "Event-driven serverless functions", category: "Serverless", icon: FunctionsIcon, load: () => import("./functions/index.jsx") },
  { id: "pubsub", title: "Pub/Sub", description: "Global real-time messaging", category: "Integration Services", icon: MessageIcon, load: () => import("./pubsub/index.jsx") },
  { id: "cloudscheduler", title: "Cloud Scheduler", description: "Fully managed cron job service", category: "Integration Services", icon: ScheduleIcon, load: () => import("./cloudscheduler/index.jsx") },
  { id: "eventarc", title: "Eventarc", description: "Route events from Google Cloud services to Cloud Run", category: "Integration Services", icon: EventarcIcon, load: () => import("./eventarc/index.jsx") },
  { id: "apigateway", title: "API Gateway", description: "Secure, manage and monitor APIs with a fully managed gateway", category: "Integration Services", icon: ApiGatewayIcon, load: () => import("./apigateway/index.jsx") },
  { id: "security/secret-manager", title: "Secret Manager", description: "Store API keys, passwords and other secrets", category: "Security", icon: SecretIcon, load: () => import("./security/secret-manager/index.jsx") },
  { id: "security/kms", title: "Cloud KMS", description: "Manage encryption keys", category: "Security", icon: KeyIcon, load: () => import("./security/kms/index.jsx") },
  { id: "iam-admin", title: "IAM & Admin", description: "Resource access control", category: "Management", icon: IamIcon, load: () => import("./iam-admin/index.jsx") },
  { id: "resource-manager", title: "Manage resources", description: "Create, organize and administer projects", category: "Management", icon: ResourceManagerIcon, load: () => import("./resource-manager/index.jsx") },
  { id: "infra-manager", title: "Infrastructure Manager", description: "Deploy and export Terraform configurations", category: "Management", icon: ResourceManagerIcon, load: () => import("./infra-manager/index.jsx") },
  { id: "artifacts", title: "Artifact Registry", description: "Store, manage and secure container images and packages", category: "CI/CD", icon: ArtifactIcon, load: () => import("./artifacts/index.jsx") },
  { id: "clouddeploy", title: "Cloud Deploy", description: "Continuous delivery pipelines, releases and rollouts", category: "CI/CD", icon: ArtifactIcon, load: () => import("./clouddeploy/index.jsx") },
  { id: "backupdr", title: "Backup and DR", description: "Backup vaults, plans and restore for Compute Engine", category: "Storage", icon: BucketIcon, load: () => import("./backupdr/index.jsx") },
  { id: "cloudbuild", title: "Cloud Build", description: "Build, test and push images on every commit", category: "CI/CD", icon: ArtifactIcon, load: () => import("./cloudbuild/index.jsx") },
  { id: "security/binauthz", title: "Binary Authorization", description: "Deploy-time image policy, attestors and attestations", category: "Security", icon: KeyIcon, load: () => import("./security/binauthz/index.jsx") },
  { id: "security/dlp", title: "Sensitive Data Protection", description: "Discover, classify and de-identify sensitive data", category: "Security", icon: KeyIcon, load: () => import("./security/dlp/index.jsx") },
  { id: "security/scc", title: "Security Command Center", description: "Findings, sources and mute rules", category: "Security", icon: KeyIcon, load: () => import("./security/scc/index.jsx") },
  { id: "security/controls", title: "Security controls", description: "Cloud Armor, VPC Service Controls and Identity-Aware Proxy: policies and a request evaluator", category: "Security", icon: KeyIcon, load: () => import("./security/controls/index.jsx") },
  { id: "vertex-ai", title: "Agent Platform", description: "Vertex AI: Gemini models, Model Garden, agents and generative AI studio", category: "AI and Machine Learning", icon: AiIcon, load: () => import("./vertex-ai/index.jsx") },
  { id: "monitoring", title: "Monitoring", description: "Metrics, dashboards, alerting, uptime checks", category: "Observability", icon: ChartIcon, load: () => import("./monitoring/index.jsx") },
  { id: "logs", title: "Logging", description: "Logs Explorer, routing and storage", category: "Observability", icon: LogIcon, load: () => import("./logs/index.jsx") },
];

export const byId = Object.fromEntries(PRODUCTS.map((p) => [p.id, p]));

/** Find the product a route path belongs to (ids may span two segments, e.g. security/kms). */
export function productFor(parts) {
  return byId[parts.slice(0, 2).join("/")] || byId[parts[0]] || null;
}

/** Classic (v3) console deep link, used until a product has its v4 module. */
