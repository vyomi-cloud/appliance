/* Azure lens service registry. One entry per service Vyomi simulates; `load` lazy-imports the
 * service's v4 module (default export {routes, ...} — see storage/index.jsx). Services without a
 * v4 module yet render an honest NotSimulated blade linking to the classic (v3) console.
 * `icon` names Vyomi's own original glyph (common/icons/azure.js) — no Microsoft service icons. */

export const CATEGORIES = ["Compute", "Containers", "Databases", "Storage", "Networking", "Integration", "Security", "Identity", "AI + machine learning", "Management and governance"];

export const SERVICES = [
  { id: "recoveryservices", title: "Recovery Services vaults", type: "Microsoft.RecoveryServices/vaults", category: "Management and governance", icon: "recoveryservices", load: () => import("./recoveryservices/index.jsx") },
  { id: "storage", title: "Storage accounts", type: "Microsoft.Storage/storageAccounts", category: "Storage", icon: "storage", load: () => import("./storage/index.jsx") },
  { id: "vms", title: "Virtual machines", type: "Microsoft.Compute/virtualMachines", category: "Compute", icon: "vms", load: () => import("./vms/index.jsx") },
  { id: "sql", title: "SQL databases", type: "Microsoft.Sql/servers/databases", category: "Databases", icon: "sql", load: () => import("./sql/index.jsx") },
  { id: "cosmos", title: "Azure Cosmos DB", type: "Microsoft.DocumentDB/databaseAccounts", category: "Databases", icon: "cosmos", load: () => import("./cosmos/index.jsx") },
  { id: "managedhsm", title: "Managed HSMs", type: "Microsoft.KeyVault/managedHSMs", category: "Security", icon: "keyvaults", load: () => import("./managedhsm/index.jsx") },
  { id: "purview", title: "Microsoft Purview", type: "Microsoft.Purview/accounts", category: "Security", icon: "keyvaults", load: () => import("./purview/index.jsx") },
  { id: "keyvaults", title: "Key vaults", type: "Microsoft.KeyVault/vaults", category: "Security", icon: "keyvaults", load: () => import("./keyvaults/index.jsx") },
  { id: "servicebus", title: "Service Bus", type: "Microsoft.ServiceBus/namespaces", category: "Integration", icon: "servicebus", load: () => import("./servicebus/index.jsx") },
  { id: "functionapp", title: "Function App", type: "Microsoft.Web/sites (functionapp)", category: "Compute", icon: "functionapp", load: () => import("./functionapp/index.jsx") },
  { id: "appservices", title: "App Services", type: "Microsoft.Web/sites", category: "Compute", icon: "appservices", load: () => import("./appservices/index.jsx") },
  { id: "vnets", title: "Virtual networks", type: "Microsoft.Network/virtualNetworks", category: "Networking", icon: "vnets", load: () => import("./vnets/index.jsx") },
  { id: "nsgs", title: "Network security groups", type: "Microsoft.Network/networkSecurityGroups", category: "Networking", icon: "nsgs", load: () => import("./nsgs/index.jsx") },
  { id: "frontdoor", title: "Front Door and CDN profiles", type: "Microsoft.Cdn/profiles", category: "Networking", icon: "vnets", load: () => import("./frontdoor/index.jsx") },
  { id: "networkmanagers", title: "Network managers", type: "Microsoft.Network/networkManagers", category: "Networking", icon: "vnets", load: () => import("./networkmanagers/index.jsx") },
  { id: "dns", title: "DNS zones", type: "Microsoft.Network/dnszones", category: "Networking", icon: "dns", load: () => import("./dns/index.jsx") },
  { id: "resourcegroups", title: "Resource groups", type: "Microsoft.Resources/resourceGroups", category: "Management and governance", icon: "resourcegroups", load: () => import("./resourcegroups/index.jsx") },
  { id: "acr", title: "Container registries", type: "Microsoft.ContainerRegistry/registries", category: "Containers", icon: "acr", load: () => import("./acr/index.jsx") },
  { id: "aks", title: "Kubernetes services", type: "Microsoft.ContainerService/managedClusters", category: "Containers", icon: "aks", load: () => import("./aks/index.jsx") },
  { id: "apim", title: "API Management services", type: "Microsoft.ApiManagement/service", category: "Integration", icon: "apim", load: () => import("./apim/index.jsx") },
  { id: "eventgrid", title: "Event Grid", type: "Microsoft.EventGrid/topics", category: "Integration", icon: "eventgrid", load: () => import("./eventgrid/index.jsx") },
  { id: "monitor", title: "Monitor", type: "Microsoft.Insights", category: "Management and governance", icon: "monitor", load: () => import("./monitor/index.jsx") },
  { id: "loganalytics", title: "Log Analytics workspaces", type: "Microsoft.OperationalInsights/workspaces", category: "Management and governance", icon: "loganalytics", load: () => import("./loganalytics/index.jsx") },
  { id: "defender", title: "Microsoft Defender for Cloud", type: "Microsoft.Security", category: "Security", icon: "defender", load: () => import("./defender/index.jsx") },
  { id: "sentinel", title: "Microsoft Sentinel", type: "Microsoft.SecurityInsights", category: "Security", icon: "defender", load: () => import("./sentinel/index.jsx") },
  { id: "entra", title: "Microsoft Entra ID", type: "Identity", category: "Identity", icon: "entra", load: () => import("./entra/index.jsx") },
  { id: "managementgroups", title: "Management groups", type: "Microsoft.Management/managementGroups", category: "Management and governance", icon: "subscriptions", load: () => import("./managementgroups/index.jsx") },
  { id: "subscriptions", title: "Subscriptions", type: "Microsoft.Resources/subscriptions", category: "Management and governance", icon: "subscriptions", load: () => import("./subscriptions/index.jsx") },
  { id: "cost", title: "Cost Management", type: "Microsoft.CostManagement", category: "Management and governance", icon: "cost", load: () => import("./cost/index.jsx") },
  { id: "cognitiveservices", title: "Azure AI services", type: "Microsoft.CognitiveServices/accounts", category: "AI + machine learning", icon: "cognitiveservices", load: () => import("./cognitiveservices/index.jsx") },
  { id: "aisearch", title: "AI Search", type: "Microsoft.Search/searchServices", category: "AI + machine learning", icon: "cognitiveservices", load: () => import("./aisearch/index.jsx") },
  { id: "foundry", title: "Microsoft Foundry", type: "Microsoft.CognitiveServices/accounts (hub)", category: "AI + machine learning", icon: "cognitiveservices", load: () => import("./foundry/index.jsx") },
  { id: "appconfiguration", title: "App Configuration", type: "Microsoft.AppConfiguration/configurationStores", category: "Integration", icon: "appconfiguration", load: () => import("./appconfiguration/index.jsx") },
  { id: "streamanalytics", title: "Stream Analytics jobs", type: "Microsoft.StreamAnalytics/streamingjobs", category: "Integration", icon: "eventgrid", load: () => import("./streamanalytics/index.jsx") },
  { id: "containerapps", title: "Container Apps", type: "Microsoft.App/containerApps", category: "Containers", icon: "containerapps", load: () => import("./containerapps/index.jsx") },
];

export const byId = Object.fromEntries(SERVICES.map((s) => [s.id, s]));

/** Home "Azure services" strip (the portal shows a short, ordered set + "More services"). */
export const HOME_TILES = ["storage", "vms", "sql", "cosmos", "functionapp", "appservices", "aks", "keyvaults"];

