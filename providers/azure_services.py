"""Azure Resource Manager (ARM) control-plane simulator.

Azure's REST surface is uniform: every resource is addressed by a canonical id
``/subscriptions/{sub}/resourceGroups/{rg}/providers/{ns}/{type}/{name}`` and
manipulated with PUT (upsert) / GET / DELETE / LIST. So instead of bespoke
handlers per service we expose ONE generic dispatcher that parses any ARM URL
and CRUDs a flat in-memory store keyed by the lower-cased resource id. This
covers all 9 first-class services plus arbitrary nested children (SQL
databases, Service Bus queues, VNet subnets, Cosmos SQL databases) with no
extra code.

The 9-service ``RESOURCE_CATALOG`` is the single source of truth shared by this
API, the Swagger split, and the Azure portal-style console.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response

from core import azure_arm_core as _arm   # one subscription per space (shared with Nano)

DEFAULT_SUBSCRIPTION = "00000000-0000-0000-0000-cloudlearn01"
DEFAULT_RG = "cloudlearn-rg"
DEFAULT_LOCATION = "eastus"

# resource-id (lower-cased) -> stored record {id, name, type, location, tags, sku, kind, properties, _created}
_state: dict[str, dict] = {}

# Azure-AsyncOperation store: opId -> {status, startTime, endTime, resourceId, method}
# Real Azure SDKs (and Terraform azurerm) treat top-level PUT/DELETE as
# long-running: the response carries an `Azure-AsyncOperation`/`Location` header
# pointing at an operation-status URL the client polls until terminal. We
# resolve immediately (status "Succeeded") so the poller completes in one round
# trip while still exercising the real LRO code path.
_operations: dict[str, dict] = {}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.0000000Z", time.gmtime())


def _public_base(request: Request | None) -> str:
    if request is None:
        return "http://localhost:9000"
    from core.app_context import request_host
    host = request_host(request.headers, (request.url.netloc if request.url else "") or "localhost:9000")
    scheme = request.headers.get("x-forwarded-proto") or (request.url.scheme if request.url else "http") or "http"
    return f"{scheme}://{host}"


# --- 9-service catalog (single source of truth) ---------------------------
# Each entry drives default property synthesis, the console grids/forms and the
# Swagger example paths. `endpoints` maps a property path to a host suffix that
# is rendered against the live simulator origin (so metadata points at the sim,
# not *.azure.com — consistent with the GCP "metadata = simulator IP" rule).
RESOURCE_CATALOG: list[dict] = [
    {
        "key": "vm", "label": "Virtual Machines", "icon": "computer",
        "namespace": "Microsoft.Compute", "type": "virtualMachines",
        "api_version": "2023-09-01", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"],
                    ["properties.hardwareProfile.vmSize", "Size"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Virtual machine name", "default": "vm-demo"},
            {"name": "properties.hardwareProfile.vmSize", "label": "Size", "default": "Standard_B1s"},
            {"name": "properties.osProfile.computerName", "label": "Computer name", "default": "vm-demo"},
        ],
        "defaults": {
            "properties": {
                "hardwareProfile": {"vmSize": "Standard_B1s"},
                "storageProfile": {"imageReference": {"publisher": "Canonical", "offer": "0001-com-ubuntu-server-jammy", "sku": "22_04-lts", "version": "latest"}},
                "osProfile": {"computerName": "__NAME__", "adminUsername": "azureuser"},
                "provisioningState": "Succeeded",
                "vmId": "__UUID__",
            },
        },
    },
    {
        "key": "storage", "label": "Storage accounts", "icon": "storage",
        "namespace": "Microsoft.Storage", "type": "storageAccounts",
        "api_version": "2023-01-01", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"],
                    ["sku.name", "SKU"], ["kind", "Kind"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Storage account name", "default": "stcloudlearn"},
            {"name": "sku.name", "label": "Performance/redundancy", "default": "Standard_LRS"},
            {"name": "kind", "label": "Kind", "default": "StorageV2"},
        ],
        "defaults": {
            "sku": {"name": "Standard_LRS", "tier": "Standard"}, "kind": "StorageV2",
            "properties": {"provisioningState": "Succeeded", "accessTier": "Hot"},
        },
        "endpoints": {"properties.primaryEndpoints.blob": "/azure-data/blob/__NAME__/",
                      "properties.primaryEndpoints.queue": "/azure-data/queue/__NAME__/",
                      "properties.primaryEndpoints.table": "/azure-data/table/__NAME__/"},
    },
    {
        "key": "sql", "label": "SQL servers", "icon": "database",
        "namespace": "Microsoft.Sql", "type": "servers",
        "api_version": "2023-05-01-preview", "scope": "rg",
        "children": [{"type": "databases", "label": "Databases", "icon": "database"}],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["properties.administratorLogin", "Admin"],
                    ["properties.state", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Server name", "default": "sql-cloudlearn"},
            {"name": "properties.administratorLogin", "label": "Admin login", "default": "sqladmin"},
            {"name": "properties.version", "label": "Version", "default": "12.0"},
        ],
        "defaults": {
            "properties": {"administratorLogin": "sqladmin", "version": "12.0", "state": "Ready"},
        },
        # Azure SQL here is HTTP-only (no TDS / port 1433). The FQDN shows the working HTTP data plane.
        "endpoints": {"properties.fullyQualifiedDomainName": "/api/console/azure-sql/databases"},
        "endpoints_force": {"properties.vyomiAccess": {
            "protocol": "HTTP data plane only (no TDS wire protocol, nothing listens on 1433; sqlcmd/JDBC/ODBC cannot connect)",
            "listDatabases": "GET __BASE__/api/console/azure-sql/databases",
            "executeSql": "POST __BASE__/api/console/azure-sql/execute  {\"db\": \"<database id>\", \"sql\": \"...\"}",
            "schema": "GET __BASE__/api/console/azure-sql/databases/<database id>/schema"}},
    },
    {
        "key": "servicebus", "label": "Service Bus", "icon": "queue",
        "namespace": "Microsoft.ServiceBus", "type": "namespaces",
        "api_version": "2022-10-01-preview", "scope": "rg",
        "notes": "CloudLearn Service Bus supports REST messaging protocol. AMQP (Advanced Message Queuing Protocol) is not supported — use HTTP REST endpoints for send/receive operations.",
        "children": [{"type": "queues", "label": "Queues", "icon": "queue"},
                     {"type": "topics", "label": "Topics", "icon": "campaign"}],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["sku.name", "Tier"], ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Namespace name", "default": "sb-cloudlearn"},
            {"name": "sku.name", "label": "Pricing tier", "default": "Standard"},
        ],
        "defaults": {
            "sku": {"name": "Standard", "tier": "Standard"},
            "properties": {
                "provisioningState": "Succeeded",
                "status": "Active",
                "serviceBusEndpoint": "__BASE__/azure-data/servicebus/__NAME__",
                "messagingProtocol": "REST (AMQP not supported in simulator)",
            },
        },
        "endpoints": {"properties.serviceBusEndpoint": "/azure-data/servicebus/__NAME__/"},
    },
    {
        "key": "cosmos", "label": "Cosmos DB", "icon": "hub",
        "namespace": "Microsoft.DocumentDB", "type": "databaseAccounts",
        "api_version": "2024-05-15", "scope": "rg",
        "children": [{"type": "sqlDatabases", "label": "SQL databases", "icon": "database"}],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["kind", "Kind"], ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Account name", "default": "cosmos-cloudlearn"},
            {"name": "kind", "label": "API", "default": "GlobalDocumentDB"},
        ],
        "defaults": {
            "kind": "GlobalDocumentDB",
            "properties": {"provisioningState": "Succeeded", "databaseAccountOfferType": "Standard",
                           "consistencyPolicy": {"defaultConsistencyLevel": "Session"}},
        },
        "endpoints": {"properties.documentEndpoint": "/azure-data/cosmos/__NAME__/"},
    },
    {
        "key": "functionapp", "label": "Function apps", "icon": "bolt",
        "namespace": "Microsoft.Web", "type": "sites",
        "api_version": "2023-12-01", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"],
                    ["kind", "Kind"], ["properties.state", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Function app name", "default": "fn-cloudlearn"},
            {"name": "properties.runtime", "label": "Runtime", "default": "python"},
        ],
        "defaults": {
            "kind": "functionapp",
            "properties": {"state": "Running", "runtime": "python", "enabled": True},
        },
        "endpoints": {"properties.defaultHostName": "/azure-data/functions/__NAME__"},
    },
    {
        "key": "apim", "label": "API Management", "icon": "api",
        "namespace": "Microsoft.ApiManagement", "type": "service",
        "api_version": "2023-05-01-preview", "scope": "rg",
        "children": [
            {"type": "apis", "label": "APIs", "icon": "api"},
            {"type": "products", "label": "Products", "icon": "inventory_2"},
            {"type": "subscriptions", "label": "Subscriptions", "icon": "subscriptions"},
        ],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["sku.name", "Tier"], ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Service name", "default": "apim-cloudlearn"},
            {"name": "sku.name", "label": "Tier", "default": "Developer"},
            {"name": "properties.publisherEmail", "label": "Publisher email", "default": "admin@cloudlearn.dev"},
        ],
        "defaults": {
            "sku": {"name": "Developer", "capacity": 1},
            "properties": {"provisioningState": "Succeeded", "publisherEmail": "admin@cloudlearn.dev",
                           "publisherName": "CloudLearn"},
        },
        "endpoints": {"properties.gatewayUrl": "/azure-data/apim/__NAME__"},
    },
    {
        "key": "vnet", "label": "Virtual networks", "icon": "lan",
        "namespace": "Microsoft.Network", "type": "virtualNetworks",
        "api_version": "2023-11-01", "scope": "rg",
        "children": [{"type": "subnets", "label": "Subnets", "icon": "lan"}],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["properties.addressSpace.addressPrefixes.0", "Address space"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Virtual network name", "default": "vnet-cloudlearn"},
            {"name": "properties.addressSpace.addressPrefixes.0", "label": "Address space (CIDR)", "default": "10.0.0.0/16"},
        ],
        "defaults": {
            "properties": {"provisioningState": "Succeeded",
                           "addressSpace": {"addressPrefixes": ["10.0.0.0/16"]}, "subnets": []},
        },
    },
    {
        "key": "nsg",
        "label": "Network Security Group",
        "icon": "security",
        "namespace": "Microsoft.Network",
        "type": "networkSecurityGroups",
        "api_version": "2023-11-01",
        "scope": "rg",
        "columns": [
            ["name", "Name"],
            ["location", "Location"],
            ["properties.provisioningState", "Status"],
        ],
        "create_fields": [
            {"name": "name", "label": "Name", "type": "text", "required": True, "default": "nsg-cloudlearn"},
            {"name": "location", "label": "Location", "type": "text", "default": "eastus"},
        ],
        "defaults": {
            "properties": {
                "provisioningState": "Succeeded",
                "securityRules": [],
            }
        },
        "children": [
            {
                "type": "securityRules",
                "key": "security_rule",
                "label": "Security Rule",
                "columns": [
                    ["name", "Name"],
                    ["properties.priority", "Priority"],
                    ["properties.direction", "Direction"],
                    ["properties.access", "Access"],
                    ["properties.protocol", "Protocol"],
                    ["properties.destinationPortRange", "Port"],
                ],
                "create_fields": [
                    {"name": "name", "label": "Name", "type": "text", "required": True},
                    {"name": "properties.priority", "label": "Priority", "type": "number", "default": 100},
                    {"name": "properties.direction", "label": "Direction", "type": "select", "options": ["Inbound", "Outbound"], "default": "Inbound"},
                    {"name": "properties.access", "label": "Access", "type": "select", "options": ["Allow", "Deny"], "default": "Allow"},
                    {"name": "properties.protocol", "label": "Protocol", "type": "select", "options": ["Tcp", "Udp", "Icmp", "*"], "default": "*"},
                    {"name": "properties.sourceAddressPrefix", "label": "Source", "type": "text", "default": "*"},
                    {"name": "properties.destinationAddressPrefix", "label": "Destination", "type": "text", "default": "*"},
                    {"name": "properties.sourcePortRange", "label": "Source Port", "type": "text", "default": "*"},
                    {"name": "properties.destinationPortRange", "label": "Destination Port", "type": "text", "default": "*"},
                ],
                "defaults": {
                    "properties": {
                        "provisioningState": "Succeeded",
                        "priority": 100,
                        "direction": "Inbound",
                        "access": "Allow",
                        "protocol": "*",
                        "sourceAddressPrefix": "*",
                        "destinationAddressPrefix": "*",
                        "sourcePortRange": "*",
                        "destinationPortRange": "*",
                    }
                }
            }
        ],
    },
    {
        "key": "eventgrid", "label": "Event Grid topics", "icon": "hub",
        "namespace": "Microsoft.EventGrid", "type": "topics",
        "api_version": "2024-06-01-preview", "scope": "rg",
        "children": [{"type": "eventSubscriptions", "label": "Event subscriptions", "icon": "subscriptions"}],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["properties.inputSchema", "Input schema"],
                    ["properties.publicNetworkAccess", "Network access"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Topic name", "default": "egtopic-cloudlearn"},
            {"name": "properties.inputSchema", "label": "Input schema", "default": "EventGridSchema"},
        ],
        "defaults": {
            "properties": {
                "inputSchema": "EventGridSchema",
                "publicNetworkAccess": "Enabled",
                "minimumTlsVersionAllowed": "1.2",
                "disableLocalAuth": False,
                "provisioningState": "Succeeded",
            },
        },
        "endpoints": {"properties.endpoint": "/azure-data/eventgrid/__NAME__/api/events"},
    },
    {
        "key": "eventgrid_namespace", "label": "Event Grid namespaces", "icon": "hub",
        "namespace": "Microsoft.EventGrid", "type": "namespaces",
        "api_version": "2023-12-15-preview", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"], ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "Namespace name", "default": "egns-cloudlearn"}],
        "defaults": {"properties": {"provisioningState": "Succeeded", "publicNetworkAccess": "Enabled",
                                     "topicSpacesConfiguration": {"state": "Disabled"}}},
    },
    {
        "key": "eventgrid_systemtopic", "label": "Event Grid system topics", "icon": "hub",
        "namespace": "Microsoft.EventGrid", "type": "systemTopics",
        "api_version": "2022-06-15", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"], ["properties.topicType", "Topic type"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "System topic name", "default": "egst-cloudlearn"}],
        "defaults": {"properties": {"provisioningState": "Succeeded", "topicType": "", "source": ""}},
    },
    {
        "key": "eventgrid_domain", "label": "Event Grid domains", "icon": "hub",
        "namespace": "Microsoft.EventGrid", "type": "domains",
        "api_version": "2024-06-01-preview", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"], ["properties.inputSchema", "Input schema"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "Domain name", "default": "egdomain-cloudlearn"}],
        "defaults": {"properties": {"inputSchema": "EventGridSchema", "publicNetworkAccess": "Enabled",
                                     "provisioningState": "Succeeded"}},
        "endpoints": {"properties.endpoint": "/azure-data/eventgrid/__NAME__/api/events"},
    },
    {
        "key": "eventgrid_partnerconfiguration", "label": "Event Grid partner configurations", "icon": "hub",
        "namespace": "Microsoft.EventGrid", "type": "partnerConfigurations",
        "api_version": "2022-06-15", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"], ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "Partner configuration name", "default": "default"}],
        "defaults": {"properties": {"provisioningState": "Succeeded", "partnerAuthorization": {"defaultMaximumExpirationTimeInDays": 7}}},
    },
    {
        "key": "eventgrid_partnertopic", "label": "Event Grid partner topics", "icon": "hub",
        "namespace": "Microsoft.EventGrid", "type": "partnerTopics",
        "api_version": "2022-06-15", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"], ["properties.activationState", "Activation state"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "Partner topic name", "default": "egpt-cloudlearn"}],
        "defaults": {"properties": {"provisioningState": "Succeeded", "activationState": "ActivationRequested"}},
    },
    {
        "key": "eventgrid_partnerregistration", "label": "Event Grid partner registrations", "icon": "hub",
        "namespace": "Microsoft.EventGrid", "type": "partnerRegistrations",
        "api_version": "2022-06-15", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"], ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "Partner registration name", "default": "egpr-cloudlearn"}],
        "defaults": {"properties": {"provisioningState": "Succeeded"}},
    },
    {
        "key": "eventgrid_partnernamespace", "label": "Event Grid partner namespaces", "icon": "hub",
        "namespace": "Microsoft.EventGrid", "type": "partnerNamespaces",
        "api_version": "2022-06-15", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"], ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "Partner namespace name", "default": "egpn-cloudlearn"}],
        "defaults": {"properties": {"provisioningState": "Succeeded", "publicNetworkAccess": "Enabled"}},
    },
    {
        "key": "keyvault", "label": "Key vaults", "icon": "vpn_key",
        "namespace": "Microsoft.KeyVault", "type": "vaults",
        "api_version": "2023-07-01", "scope": "rg",
        "children": [{"type": "secrets", "label": "Secrets", "icon": "key"},
                     {"type": "keys", "label": "Keys", "icon": "lock"}],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["properties.sku.name", "Pricing tier"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Key vault name", "default": "kv-cloudlearn"},
            {"name": "properties.tenantId", "label": "Tenant ID",
             "default": "00000000-0000-0000-0000-000000000000"},
            {"name": "properties.sku.name", "label": "Pricing tier", "default": "standard"},
        ],
        "defaults": {
            "properties": {
                "tenantId": "00000000-0000-0000-0000-000000000000",
                "sku": {"family": "A", "name": "standard"},
                "accessPolicies": [],
                "enabledForDeployment": False,
                "enabledForDiskEncryption": False,
                "enabledForTemplateDeployment": False,
                "enableSoftDelete": True,
                "softDeleteRetentionInDays": 90,
                "enableRbacAuthorization": False,
                "enablePurgeProtection": False,
                "provisioningState": "Succeeded",
            },
        },
        "endpoints": {"properties.vaultUri": "/azure-data/keyvault/__NAME__/"},
        "endpoints_force": {"properties.vaultUri": "__BASE__/azure-data/keyvault/__NAME__/"},   # https://<n>.vault.azure.net/ is not reachable here
    },
    {
        "key": "app", "label": "Container Apps", "icon": "deployed_code",
        "namespace": "Microsoft.App", "type": "containerApps",
        "api_version": "2024-03-01", "scope": "rg",
        "banner": "Control plane for Azure Container Apps (managed environments, apps, revisions, jobs). On the Pro/Max Docker backend each active revision runs its image as a real container; below Pro the service is control-plane only.",
        "children": [{"type": "revisions", "label": "Revisions", "icon": "history"}],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["properties.latestRevisionName", "Latest revision"],
                    ["properties.latestRevisionFqdn", "Application URL"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Container app name", "default": "ca-cloudlearn"},
            {"name": "properties.template.containers.0.image", "label": "Container image",
             "default": "mcr.microsoft.com/k8se/quickstart:latest"},
            {"name": "properties.configuration.ingress.targetPort", "label": "Ingress target port", "type": "number", "default": 80},
            {"name": "properties.configuration.ingress.external", "label": "Ingress traffic",
             "type": "select", "options": ["true", "false"], "default": "true"},
            {"name": "properties.template.scale.minReplicas", "label": "Min replicas", "type": "number", "default": 1},
            {"name": "properties.template.scale.maxReplicas", "label": "Max replicas", "type": "number", "default": 10},
        ],
        "defaults": {
            "kind": "containerapps",
            "properties": {"provisioningState": "Succeeded", "runningStatus": "Running"},
        },
    },
    {
        "key": "appenv", "label": "Container Apps Environments", "icon": "cloud_circle", "hidden": True,
        "namespace": "Microsoft.App", "type": "managedEnvironments",
        "api_version": "2024-03-01", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"],
                    ["properties.defaultDomain", "Default domain"], ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "Environment name", "default": "cae-cloudlearn"}],
        "defaults": {"kind": "Managed", "properties": {"provisioningState": "Succeeded"}},
    },
    {
        "key": "appjob", "label": "Container Apps Jobs", "icon": "work", "hidden": True,
        "namespace": "Microsoft.App", "type": "jobs",
        "api_version": "2024-03-01", "scope": "rg",
        "columns": [["name", "Name"], ["location", "Location"],
                    ["properties.configuration.triggerType", "Trigger type"], ["properties.provisioningState", "Status"]],
        "create_fields": [{"name": "name", "label": "Job name", "default": "job-cloudlearn"}],
        "defaults": {"properties": {"provisioningState": "Succeeded"}},
    },
    {
        "key": "appconfiguration", "label": "App Configuration", "icon": "tune",
        "namespace": "Microsoft.AppConfiguration", "type": "configurationStores",
        "api_version": "2024-05-01", "scope": "rg",
        "banner": "Centralized key-values and feature flags. The native App Configuration SDKs and `az appconfig kv` talk to this store's endpoint (connection string from Access settings); the Configuration explorer edits the same data.",
        "children": [{"type": "keyValues", "label": "Key-values", "icon": "list"}],
        "columns": [["name", "Name"], ["location", "Location"],
                    ["sku.name", "Pricing tier"],
                    ["properties.endpoint", "Endpoint"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Resource name", "default": "appconfig-cloudlearn"},
            {"name": "sku.name", "label": "Pricing tier (Free, Developer, Standard, Premium)", "default": "Standard"},
            {"name": "properties.disableLocalAuth", "label": "Disable access keys, Entra ID only (true/false)", "default": "false"},
            {"name": "properties.softDeleteRetentionInDays", "label": "Soft-delete retention (days)", "type": "number", "default": 7},
        ],
        "defaults": {
            "sku": {"name": "Standard"},
            "properties": {"provisioningState": "Succeeded", "disableLocalAuth": False, "publicNetworkAccess": "Enabled"},
        },
    },
    {
        "key": "dns", "label": "DNS zones", "icon": "dns",
        "namespace": "Microsoft.Network", "type": "dnsZones",
        "api_version": "2018-05-01", "scope": "rg",
        "banner": "Host a domain's DNS records in Azure DNS. Record sets (A, AAAA, CNAME, MX, NS, TXT, SRV, CAA, PTR) behave like Azure: the SDKs, `az network dns` and the Record sets tab edit the same data, and Test query answers from the zone offline (no registrar delegation happens).",
        "children": [{"type": "A", "label": "Record sets", "icon": "list"}],
        "columns": [["name", "Name"], ["properties.zoneType", "Type"],
                    ["properties.numberOfRecordSets", "Record sets"],
                    ["properties.nameServers", "Name servers"],
                    ["location", "Location"]],
        "create_fields": [
            {"name": "name", "label": "Zone name", "default": "cloudlearn.example.com"},
            {"name": "properties.zoneType", "label": "Zone type", "type": "select",
             "options": ["Public", "Private"], "default": "Public"},
        ],
        "defaults": {
            "location": "global",
            "properties": {"zoneType": "Public"},
        },
    },
    {
        "key": "monitor", "label": "Monitor alerts", "icon": "notifications_active",
        "namespace": "Microsoft.Insights", "type": "metricAlerts",
        "api_version": "2018-03-01", "scope": "rg",
        "banner": "Azure Monitor metric alert rules. Action groups, activity log alerts and autoscale settings (Microsoft.Insights) are managed in the detail tabs; the Azure Monitor SDKs, `az monitor` and these blades edit the same data.",
        "children": [{"type": "actionGroups", "label": "Action groups", "icon": "campaign"}],
        "columns": [["name", "Name"], ["properties.severity", "Severity"],
                    ["properties.enabled", "Enabled"],
                    ["properties.evaluationFrequency", "Evaluation frequency"],
                    ["properties.windowSize", "Window size"],
                    ["properties.scopes", "Scopes"],
                    ["location", "Location"]],
        "create_fields": [
            {"name": "name", "label": "Alert rule name", "default": "cloudlearn-cpu-high"},
            {"name": "properties.scopes.0", "label": "Scope (resource id)",
             "default": "/subscriptions/00000000-0000-0000-0000-cloudlearn01/resourceGroups/cloudlearn-rg/providers/Microsoft.Compute/virtualMachines/cloudlearn-vm"},
            {"name": "properties.criteria.allOf.0.name", "label": "Condition name", "default": "HighCpu"},
            {"name": "properties.criteria.allOf.0.metricName", "label": "Metric", "default": "Percentage CPU"},
            {"name": "properties.criteria.allOf.0.operator", "label": "Operator", "default": "GreaterThan"},
            {"name": "properties.criteria.allOf.0.timeAggregation", "label": "Aggregation", "default": "Average"},
            {"name": "properties.criteria.allOf.0.threshold", "label": "Threshold", "default": "80"},
            {"name": "properties.severity", "label": "Severity (0-4)", "default": "3"},
            {"name": "properties.evaluationFrequency", "label": "Evaluate every", "default": "PT1M"},
            {"name": "properties.windowSize", "label": "Window size", "default": "PT5M"},
            {"name": "properties.enabled", "label": "Enabled", "default": "true"},
        ],
        "defaults": {
            "location": "global",
            "properties": {"severity": 3, "enabled": True, "evaluationFrequency": "PT1M", "windowSize": "PT5M"},
        },
    },
    {
        "key": "operationalinsights", "label": "Log Analytics", "icon": "query_stats",
        "namespace": "Microsoft.OperationalInsights", "type": "workspaces",
        "api_version": "2022-10-01", "scope": "rg",
        "banner": "Log Analytics workspaces (Microsoft.OperationalInsights). Saved searches, tables (retention, plan, custom _CL tables), data sources and shared keys are managed in the detail tabs; the Log Analytics management SDKs, `az monitor log-analytics` and these blades edit the same data. The KQL query data plane is not emulated.",
        "children": [{"type": "savedSearches", "label": "Saved searches", "icon": "bookmark"}],
        "columns": [["name", "Name"], ["properties.sku.name", "Pricing tier"],
                    ["properties.retentionInDays", "Retention (days)"],
                    ["properties.customerId", "Workspace ID"],
                    ["properties.provisioningState", "Provisioning state"],
                    ["location", "Location"]],
        "create_fields": [
            {"name": "name", "label": "Workspace name", "default": "cloudlearn-law"},
            {"name": "properties.sku.name", "label": "Pricing tier", "type": "select",
             "options": ["PerGB2018", "Free", "Standalone", "PerNode", "Standard", "Premium"], "default": "PerGB2018"},
            {"name": "properties.retentionInDays", "label": "Retention (days)", "default": "30"},
        ],
        "defaults": {
            "location": "eastus",
            "properties": {"sku": {"name": "PerGB2018"}, "retentionInDays": 30},
        },
    },
    {
        "key": "cognitiveservices", "label": "Azure AI services", "icon": "psychology",
        "namespace": "Microsoft.CognitiveServices", "type": "accounts",
        "api_version": "2024-10-01", "scope": "rg",
        "banner": "Azure AI services accounts (OpenAI, AI Services, Language, Vision, Speech, Document Intelligence, Content Safety). Control plane only: accounts, keys, model deployments, commitment plans and content filters behave like Azure; model inference is not served.",
        "children": [{"type": "deployments", "label": "Model deployments", "icon": "model_training"}],
        "columns": [["name", "Name"], ["location", "Location"], ["kind", "Kind"],
                    ["sku.name", "Pricing tier"],
                    ["properties.endpoint", "Endpoint"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "Resource name", "default": "ai-cloudlearn"},
            {"name": "kind", "label": "Kind (OpenAI, AIServices, TextAnalytics, ComputerVision, SpeechServices, FormRecognizer, ContentSafety, ...)", "default": "OpenAI"},
            {"name": "sku.name", "label": "Pricing tier (F0, S0, S, S1, ...)", "default": "S0"},
            {"name": "properties.customSubDomainName", "label": "Custom subdomain name", "default": "ai-cloudlearn"},
            {"name": "properties.publicNetworkAccess", "label": "Public network access", "type": "select",
             "options": ["Enabled", "Disabled"], "default": "Enabled"},
        ],
        "defaults": {
            "kind": "OpenAI",
            "sku": {"name": "S0"},
            "properties": {"provisioningState": "Succeeded", "publicNetworkAccess": "Enabled"},
        },
    },
    {
        "key": "role_definition",
        "label": "Role Definition",
        "icon": "admin_panel_settings",
        "namespace": "Microsoft.Authorization",
        "type": "roleDefinitions",
        "api_version": "2022-04-01",
        "scope": "sub",
        "columns": [
            ["name", "Name"],
            ["properties.roleName", "Role Name"],
            ["properties.type", "Type"],
        ],
        "create_fields": [
            {"name": "name", "label": "Role definition name (GUID)", "type": "text", "default": "__UUID__"},
            {"name": "properties.roleName", "label": "Role Name", "type": "text", "required": True, "default": "Custom Role - CloudLearn"},
            {"name": "properties.description", "label": "Description", "type": "text", "default": "Custom role created from the Vyomi console"},
            {"name": "properties.type", "label": "Type", "type": "select", "options": ["BuiltInRole", "CustomRole"], "default": "CustomRole"},
        ],
        "defaults": {
            "properties": {
                "type": "CustomRole",
                "permissions": [{"actions": ["*"], "notActions": []}],
                "assignableScopes": ["/"],
            }
        },
    },
    {
        "key": "rediscache", "label": "Azure Cache for Redis", "icon": "memory",
        "namespace": "Microsoft.Cache", "type": "redis",
        "api_version": "2024-03-01", "scope": "rg",
        "banner": "Azure Cache for Redis (Microsoft.Cache/redis). Control plane only: the cache instance, its SKU and access keys behave like Azure; there is no real Redis data-plane protocol server behind it.",
        "columns": [["name", "Name"], ["location", "Location"],
                    ["sku.name", "Pricing tier"],
                    ["properties.hostName", "Host name"],
                    ["properties.provisioningState", "Status"]],
        "create_fields": [
            {"name": "name", "label": "DNS name", "default": "cloudlearn-redis"},
            {"name": "sku.name", "label": "SKU", "type": "select", "options": ["Basic", "Standard", "Premium"], "default": "Basic"},
            {"name": "sku.family", "label": "SKU family", "type": "select", "options": ["C", "P"], "default": "C"},
            {"name": "sku.capacity", "label": "SKU capacity", "default": "0"},
        ],
        "defaults": {
            "sku": {"name": "Basic", "family": "C", "capacity": 0},
            "properties": {
                "provisioningState": "Succeeded", "redisVersion": "6.0", "enableNonSslPort": False,
                "hostName": "__NAME__.redis.cache.windows.net", "sslPort": 6380, "port": 6379,
                "publicNetworkAccess": "Enabled",
            },
        },
    },
    {
        "key": "dataexplorer", "label": "Azure Data Explorer cluster", "icon": "hub",
        "namespace": "Microsoft.Kusto", "type": "clusters",
        "api_version": "2023-08-15", "scope": "rg",
        "banner": "Azure Data Explorer clusters (Microsoft.Kusto/clusters). Control plane only: the cluster resource, its SKU and state behave like Azure; there is no real Kusto query engine behind it.",
        "columns": [["name", "Name"], ["location", "Location"],
                    ["sku.name", "SKU"], ["properties.state", "State"],
                    ["properties.uri", "Query URI"]],
        "create_fields": [
            {"name": "name", "label": "Cluster name", "default": "cloudlearnkusto"},
            {"name": "sku.name", "label": "SKU", "default": "Standard_D11_v2"},
            {"name": "sku.tier", "label": "Tier", "type": "select", "options": ["Basic", "Standard"], "default": "Standard"},
            {"name": "sku.capacity", "label": "Instance count", "default": "2"},
        ],
        "defaults": {
            "sku": {"name": "Standard_D11_v2", "tier": "Standard", "capacity": 2},
            "properties": {
                "state": "Running", "provisioningState": "Succeeded",
                "uri": "https://__NAME__.kusto.windows.net",
                "dataIngestionUri": "https://ingest-__NAME__.kusto.windows.net",
            },
        },
    },
    {
        "key": "rbac", "label": "Entra ID / RBAC", "icon": "admin_panel_settings",
        "namespace": "Microsoft.Authorization", "type": "roleAssignments",
        "api_version": "2022-04-01", "scope": "rg",
        "columns": [["name", "Assignment id"],
                    ["properties.principalId", "Principal"],
                    ["properties.roleDefinitionId", "Role"]],
        "create_fields": [
            {"name": "name", "label": "Assignment name (GUID)", "default": "__UUID__"},
            {"name": "properties.principalId", "label": "Principal (object id)", "default": "user@cloudlearn.dev"},
            {"name": "properties.roleDefinitionId", "label": "Role", "default": "Contributor"},
        ],
        "defaults": {
            "properties": {"principalType": "User", "scope": ""},
        },
    },
]

_BY_TYPE = {(c["namespace"].lower(), c["type"].lower()): c for c in RESOURCE_CATALOG}


# --- helpers ---------------------------------------------------------------
def _set_path(obj: dict, dotted: str, value: Any) -> None:
    """Set a value at a dotted path, creating dicts/lists as needed. Numeric
    segments index into a list (auto-extended)."""
    parts = dotted.split(".")
    cur = obj
    for i, p in enumerate(parts):
        last = i == len(parts) - 1
        nxt = parts[i + 1] if not last else None
        if p.isdigit():
            idx = int(p)
            if not isinstance(cur, list):
                return
            while len(cur) <= idx:
                cur.append({} if (nxt is not None and not nxt.isdigit()) else ([] if nxt is not None else None))
            if last:
                cur[idx] = value
            else:
                if not isinstance(cur[idx], (dict, list)):
                    cur[idx] = [] if nxt.isdigit() else {}
                cur = cur[idx]
        else:
            if last:
                cur[p] = value
            else:
                if not isinstance(cur.get(p), (dict, list)):
                    cur[p] = [] if (nxt and nxt.isdigit()) else {}
                cur = cur[p]


def _get_path(obj: Any, dotted: str) -> Any:
    cur = obj
    for p in dotted.split("."):
        if isinstance(cur, list) and p.isdigit():
            idx = int(p)
            cur = cur[idx] if idx < len(cur) else None
        elif isinstance(cur, dict):
            cur = cur.get(p)
        else:
            return None
        if cur is None:
            return None
    return cur


def _merge(base: dict, overlay: dict) -> dict:
    out = dict(base)
    for k, v in (overlay or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _expand_tokens(obj: Any, name: str, base: str) -> Any:
    if isinstance(obj, str):
        return (obj.replace("__UUID__", str(uuid.uuid4()))
                   .replace("__NAME__", name)
                   .replace("__BASE__", base))
    if isinstance(obj, dict):
        return {k: _expand_tokens(v, name, base) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_expand_tokens(v, name, base) for v in obj]
    return obj


_APIM_DEFAULT_POLICY = ("<policies>\r\n  <inbound />\r\n  <backend>\r\n    <forward-request />\r\n"
                        "  </backend>\r\n  <outbound />\r\n  <on-error />\r\n</policies>")


def _apim_default_policy(type_chain, names, state, rid=""):
    """A new API Management service ships with the default global policy, so
    GET .../service/{n}/policies/policy returns it instead of 404 until PUT."""
    if (len(type_chain) == 3 and len(names) == 2 and names[1].lower() == "policy"
            and type_chain[1].lower() == "service" and type_chain[2].lower() == "policies"
            and type_chain[0].lower() == "microsoft.apimanagement"):
        parent = rid.rsplit("/policies/", 1)[0].lower()
        if parent in state:
            return {"id": rid, "name": "policy", "type": "Microsoft.ApiManagement/service/policies",
                    "properties": {"format": "xml", "value": _APIM_DEFAULT_POLICY}}
    return None


# Singleton child resources real ARM always answers with (GET before any PUT): {type-chain tail -> default properties} (endurance F406)
_SINGLETON_DEFAULTS = {
    ("microsoft.storage", "storageaccounts", "blobservices"): {"cors": {"corsRules": []}, "deleteRetentionPolicy": {"enabled": False},
        "containerDeleteRetentionPolicy": {"enabled": False}, "isVersioningEnabled": False, "changeFeed": {"enabled": False}},
    ("microsoft.storage", "storageaccounts", "fileservices"): {"cors": {"corsRules": []}, "shareDeleteRetentionPolicy": {"enabled": True, "days": 7}},
    ("microsoft.storage", "storageaccounts", "queueservices"): {"cors": {"corsRules": []}},
    ("microsoft.storage", "storageaccounts", "tableservices"): {"cors": {"corsRules": []}},
    ("microsoft.sql", "servers", "sqlvulnerabilityassessments"): {"state": "Disabled"},
    ("microsoft.servicebus", "namespaces", "networkrulesets"): {"defaultAction": "Allow", "publicNetworkAccess": "Enabled", "trustedServiceAccessEnabled": False, "ipRules": [], "virtualNetworkRules": []},
    ("microsoft.sql", "servers", "connectionpolicies"): {"connectionType": "Default"},
    ("microsoft.sql", "servers", "auditingsettings"): {"state": "Disabled", "retentionDays": 0, "auditActionsAndGroups": [], "isStorageSecondaryKeyInUse": False, "isAzureMonitorTargetEnabled": False, "queueDelayMs": 1000},
    ("microsoft.sql", "servers", "extendedauditingsettings"): {"state": "Disabled", "retentionDays": 0, "auditActionsAndGroups": [], "isStorageSecondaryKeyInUse": False, "isAzureMonitorTargetEnabled": False, "queueDelayMs": 1000},
    ("microsoft.sql", "servers", "devopsauditingsettings"): {"state": "Disabled", "isAzureMonitorTargetEnabled": False, "queueDelayMs": 1000},
    ("microsoft.sql", "servers", "securityalertpolicies"): {"state": "Disabled", "disabledAlerts": [], "emailAddresses": [], "emailAccountAdmins": False, "retentionDays": 0},
    ("microsoft.sql", "servers", "advancedthreatprotectionsettings"): {"state": "Disabled"},
    ("microsoft.sql", "servers", "encryptionprotector"): {"serverKeyType": "ServiceManaged", "serverKeyName": "ServiceManaged", "autoRotationEnabled": False},
    ("microsoft.sql", "servers", "vulnerabilityassessments"): {"recurringScans": {"isEnabled": False, "emailSubscriptionAdmins": True, "emails": []}},
}


def _singleton_default(type_chain, names, rid):
    """GET of a not-yet-written 'default'-style singleton under an existing parent -> the real default document."""
    if len(type_chain) == 3 and len(names) == 2:
        props = _SINGLETON_DEFAULTS.get(tuple(t.lower() for t in type_chain))
        if props is not None and rid.rsplit("/", 2)[0].lower() in _state:
            import copy as _c
            return {"id": rid, "name": names[1], "type": "/".join(type_chain), "properties": _c.deepcopy(props)}
    return None


def _canonical_id(sub: str, rg: str | None, type_chain: list[str], names: list[str]) -> str:
    seg = [f"/subscriptions/{sub}"]
    if rg:
        seg.append(f"resourceGroups/{rg}")
    seg.append("providers")
    # interleave type/name
    ns = type_chain[0]
    seg.append(ns)
    rest_types = type_chain[1:]
    seg.append(rest_types[0])
    for i, nm in enumerate(names):
        seg.append(nm)
        if i + 1 < len(rest_types):
            seg.append(rest_types[i + 1])
    return "/".join(seg)


def _view(rec: dict) -> dict:
    # Return a copy without the internal bookkeeping keys.
    out = {k: v for k, v in rec.items() if not k.startswith("_")}
    props = out.get("properties")
    if isinstance(props, dict) and "administratorLoginPassword" in props:
        # Real Azure never returns the SQL admin password; it stays stored for the data plane.
        out["properties"] = {k: v for k, v in props.items() if k != "administratorLoginPassword"}
        props = out["properties"]
    osp = props.get("osProfile") if isinstance(props, dict) else None
    if isinstance(osp, dict) and "adminPassword" in osp:
        # Real ARM never echoes a VM's adminPassword (the Docker guest is still provisioned from the stored value).
        out["properties"] = {**props, "osProfile": {k: v for k, v in osp.items() if k != "adminPassword"}}
    return out


# Map ARM resource type → CloudSim bundle key for non-compute services.
_ARM_TYPE_BUNDLE: dict[str, str] = {
    "microsoft.sql/servers": "azure_sql",
    "microsoft.sql/servers/databases": "azure_sql",
    "microsoft.storage/storageaccounts": "azure_storage",
    "microsoft.web/sites": "azure_functions",
    "microsoft.servicebus/namespaces": "azure_servicebus",
    "microsoft.documentdb/databaseaccounts": "azure_cosmos",
    "microsoft.apimanagement/service": "azure_apim",
    "microsoft.eventgrid/topics": "azure_eventgrid",
    "microsoft.network/virtualnetworks": "azure_vnet",
}


def _cloudsim_sync_arm_service(full_type: str, rid: str, leaf_name: str,
                               location: str, action: str = "upsert") -> None:
    """Sync non-compute ARM resources to CloudSim via the generic helper."""
    bundle_key = _ARM_TYPE_BUNDLE.get(full_type.lower())
    if not bundle_key:
        return
    try:
        import server as _srv
        resource = {"name": leaf_name, "location": location}
        service = bundle_key.replace("azure_", "")
        _srv._cloudsim_sync_service_resource(
            "azure", service, full_type, rid, resource, bundle_key, action=action, region=location,
        )
    except Exception:
        pass


# --- generic ARM dispatcher ------------------------------------------------
def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _record_usage(event: str, detail: dict | None = None) -> None:
    """Notify the platform of a control-plane mutation so the CloudSim resource
    graph + summary rebuild from the DB (same hook AWS/GCP handlers use). Never
    breaks the request."""
    try:
        from core.app_context import record_usage
        record_usage(event, detail or {})
    except Exception:
        pass


def _make_operation(resource_id: str, method: str, result: dict | None = None) -> str:
    op_id = uuid.uuid4().hex
    now = _now()
    _operations[op_id] = {"id": op_id, "name": op_id, "status": "Succeeded",
                          "startTime": now, "endTime": now,
                          "resourceId": resource_id, "method": method}
    if result:       # POST actions whose final (Location) response carries a body, e.g. Container Apps job start
        _operations[op_id]["result"] = result
    return op_id


def _lro_headers(base: str, op_id: str, api_version: str) -> dict:
    url = f"{base}/api/azure/operations/{op_id}?api-version={api_version}"
    return {"Azure-AsyncOperation": url, "Location": url, "Retry-After": "0"}


def _is_lro_type(namespace: str, type_chain: list[str]) -> bool:
    # Top-level resources are long-running, except RBAC role assignments
    # (synchronous in real Azure).
    if namespace.lower() == "microsoft.documentdb" and len(type_chain) >= 3:    # Cosmos sqlDatabases/containers PUT are LROs; SDK rejects 201 (endurance F409)
        return True
    return len(type_chain) == 2 and namespace.lower() != "microsoft.authorization"


async def handle_arm(request: Request, rest: str) -> JSONResponse:
    """ARM entry: user-assigned managed identity validation/resolution wraps EVERY offline engine."""
    method = request.method.upper()
    ua = None
    if method in ("PUT", "PATCH"):
        try:
            ua = ((await _safe_json(request)).get("identity") or {}).get("userAssignedIdentities")
        except Exception:
            ua = None
        from core.azure_arm_core import missing_identity_ref
        missing = missing_identity_ref(_state, ua)
        if missing:
            return _error(400, "ResourceNotFound", f"The Resource '{missing}' of type 'Microsoft.ManagedIdentity/userAssignedIdentities' was not found.")
    _body = b""
    if method in ("PUT", "PATCH", "POST", "DELETE"):
        try:
            _body = await request.body()
        except Exception:
            _body = b""
    resp = await _handle_arm_inner(request, rest)
    if method != "GET" and not getattr(request.state, "_arm_core_recorded", False):
        # Security audit feed (Defender alerts, workflow automations): the shared ARM core records every write it serves; a write the
        # offline catalog served itself (Storage accounts, Key Vaults, NSGs, ...) must reach the same feed or Defender never raises.
        try:
            from core import azure_security_core as _sec
            _sub = rest.split("/", 1)[0]
            _feed = _sec.audit_feed(_state, _sub)
            _n0, _last0 = len(_feed), (_feed[-1] if _feed else None)
            _sec.record_call(_state, _sub, method, "/subscriptions/" + rest.split("?")[0], _body.decode("utf-8", "replace"), resp.status_code)
            if len(_feed) != _n0 or (_feed and _feed[-1] is not _last0):
                # a security-relevant write: Sentinel NRT analytics rules fire now (fire-on-event), exactly as in core/azure_arm_core.AzureArm.handle
                from core import azure_sentinel_core as _sentinel
                _sentinel.on_event(_state, _sub, list(_feed))
        except Exception:
            pass
    if ua and resp.status_code < 300:
        from core.azure_arm_core import resolve_identity_refs
        rec = _state.get(("/subscriptions/" + rest.split("?")[0].strip("/")).lower())
        if rec is not None:
            resolve_identity_refs(rec, _state)
    return resp


def _core_owned_extension(after: list[str]) -> bool:
    """True for ARM extension resources that a dedicated shared-core engine owns and that must not reach the generic extension store:
    Microsoft Sentinel (workspaces/{ws}/providers/Microsoft.SecurityInsights/...: core/azure_sentinel_core.py) and policy states /
    remediations / exemptions re-entering any scope (Microsoft.PolicyInsights/*, Microsoft.Authorization/policyExemptions: core/azure_policy_ext_core.py)."""
    from core import azure_sentinel_core as _sent
    low = [c.lower() for c in after]
    if low and low[0] == "microsoft.operationalinsights" and _sent.handles(after[1:]):
        return True
    return any(low[i] == "providers" and low[i + 1] in ("microsoft.policyinsights", "microsoft.authorization")
               and (low[i + 1] == "microsoft.policyinsights" or (i + 2 < len(low) and low[i + 2] == "policyexemptions"))
               for i in range(1, len(low) - 1, 2))


# Namespaces whose dedicated core answers checkNameAvailability with real taken/invalid results
_OWN_NAME_CHECK_NAMESPACES = {"microsoft.appconfiguration", "microsoft.search", "microsoft.support"}

async def _handle_arm_inner(request: Request, rest: str) -> JSONResponse:
    """Parse `/subscriptions/{rest}` and CRUD the in-memory ARM store."""
    base = _public_base(request)
    method = request.method.upper()
    segs = [s for s in rest.split("/") if s != ""]
    if not segs:
        return _error(400, "BadRequest", "Missing subscription id.")
    if not _arm.is_space_subscription(segs[0]):
        code, err = _arm.subscription_not_found(segs[0])
        return JSONResponse(status_code=code, content=err)
    _arm.adopt_foreign_subscriptions(_state)
    sub = DEFAULT_SUBSCRIPTION
    rest_segs = segs[1:]

    # GET /subscriptions/{sub}, Microsoft.Subscription/rename and subscription-scope tags
    # (Microsoft.Resources/tags/default) and subscription-scope locks — the subscription blade —
    # are the shared core ARM engine's, over the persisted per-subscription names/tags.
    low0 = [s.lower() for s in rest_segs]
    # Microsoft.Insights extension resources scoped to ANY other resource's id (…/providers/{ns}/{type}/{name}/providers/Microsoft.Insights/
    # diagnosticSettings|metrics|metricDefinitions): the shared core ARM engine owns them (settings are real Monitor records the diagnostic
    # pipeline delivers from). Without this the generic catalog stored them as an inert "<type>/providers/diagnosticSettings" stub.
    _prov = [i for i, x in enumerate(low0) if x == "providers"]
    _nested_insights = len(_prov) >= 2 and any(
        i + 2 < len(low0) and low0[i + 1] == "microsoft.insights" and low0[i + 2] in ("diagnosticsettings", "diagnosticsettingscategories", "metrics", "metricdefinitions")
        for i in _prov[1:])
    if (_nested_insights or not rest_segs
            or low0 == ["locations"]                   # subscription locations list
            or low0 == ["resources"]                   # the subscription's generic resource list
            or low0 == ["providers"]                   # resource providers: list / get / (un)register
            or (len(low0) == 2 and low0[0] == "providers")
            or (len(low0) == 3 and low0[0] == "providers" and low0[2] in ("register", "unregister"))
            or (len(low0) >= 3 and low0[0] == "providers"
                and ((low0[1] == "microsoft.subscription" and low0[2] == "rename")
                     or (low0[1] == "microsoft.resources" and low0[2] == "tags")
                     or low0[1] in ("microsoft.security", "microsoft.advisor", "microsoft.resourcehealth", "microsoft.resourcegraph", "microsoft.support")   # Support / Defender / Advisor / Resource health cores
                     or (low0[1] == "microsoft.authorization"
                         and low0[2] in ("locks", "roleassignments", "roledefinitions", "checkaccess", "classicadministrators"))))):
        return await _handle_core_arm(request, method, rest, base)

    # v4 C0f — resource groups themselves (collection / item with real tags + cascade
    # delete), a group's generic `/resources` list and its own Microsoft.Authorization/locks
    # are the shared core ARM engine's (what Nano serves); the offline stub here returned a
    # tag-less group for any name and ignored PATCH. A group delete first deprovisions the
    # real runtimes (VMs, databases) of the resources it cascades away.
    low = [s.lower() for s in rest_segs]
    if low[0] == "resourcegroups" and (
            len(low) <= 2
            or (len(low) == 3 and low[2] == "resources")
            or (len(low) == 3 and low[2] in ("exporttemplate", "importterraform", "validatemoveresources", "moveresources"))
            or (len(low) >= 5 and low[2] == "providers" and low[3] == "microsoft.authorization"
                and low[4] in ("locks", "roleassignments", "roledefinitions", "checkaccess"))
            or (len(low) >= 4 and low[2] == "providers" and low[3] in ("microsoft.security", "microsoft.resourcehealth"))):
        if method == "DELETE" and len(low) == 2:
            for rec in [r for r in list(_state.values())
                        if isinstance(r, dict) and r.get("_sub") == sub and (r.get("_rg") or "").lower() == low[1]]:
                _deprovision_on_delete(str(rec.get("_type") or ""), rec)
        return await _handle_core_arm(request, method, rest, base)

    # Resource-group collection / item: /subscriptions/{sub}/resourcegroups[/{rg}]
    if rest_segs[0].lower() == "resourcegroups" and (len(rest_segs) == 1 or
                                                      (len(rest_segs) == 2)):
        if len(rest_segs) == 1:
            if method == "GET":
                return JSONResponse({"value": _arm.list_resource_groups(_state)})
            return _error(405, "MethodNotAllowed", "Use PUT /resourcegroups/{name}.")
        if method == "DELETE":
            _cascade_rg_delete_runtime(rest_segs[1])
        code, body = _arm.resource_group_item(_state, method, rest_segs[1], await _safe_json(request))
        return JSONResponse(status_code=code, content=body)

    if len(rest_segs) == 3 and rest_segs[0].lower() == "resourcegroups" \
            and rest_segs[2].lower() == "resources" and method == "GET":
        res = _arm.list_group_resources(_state, rest_segs[1])
        if res is None:
            code, body = _arm.resource_group_item(_state, "GET", rest_segs[1], {})
            return JSONResponse(status_code=code, content=body)
        return JSONResponse({"value": res})

    # Provider resources. Two scopes:
    #   subscription scope: /subscriptions/{sub}/providers/{ns}/{type}[/{name}...]
    #   RG scope:           /subscriptions/{sub}/resourceGroups/{rg}/providers/{ns}/{type}[/...]
    rg = None
    idx = 0
    if rest_segs[0].lower() == "resourcegroups":
        if len(rest_segs) < 2:
            return _error(400, "BadRequest", "Missing resource group name.")
        rg = rest_segs[1]
        idx = 2
    if idx >= len(rest_segs) or rest_segs[idx].lower() != "providers":
        return _error(400, "BadRequest", f"Unrecognized ARM path: /subscriptions/{rest}")
    after = rest_segs[idx + 1:]
    # Provider registration endpoints (some fluent SDKs probe these):
    #   GET  /subscriptions/{sub}/providers                  -> list providers
    #   GET  /subscriptions/{sub}/providers/{ns}             -> provider info
    #   POST /subscriptions/{sub}/providers/{ns}/register    -> register
    if len(after) == 0 and method == "GET":
        return JSONResponse({"value": [_provider_info(n) for n in sorted({c["namespace"] for c in RESOURCE_CATALOG})]})
    if len(after) == 1 and method == "GET":
        return JSONResponse(_provider_info(after[0]))
    if len(after) == 2 and after[1].lower() == "register" and method == "POST":
        return JSONResponse(_provider_info(after[0]))
    if len(after) < 2:
        return _error(400, "BadRequest", "Missing provider namespace/type.")

    # Management locks guard every write under a locked scope; locks, identities,
    # resource health, NICs/public IPs, auto-shutdown schedules, run commands and
    # restore points are modelled by the shared core (same file Nano runs).
    from core import azure_arm_ext_core as _ext
    if _core_owned_extension(after):
        # Same order as core/azure_arm_core.AzureArm.handle: these extension resources are answered by their own v4 engine BEFORE the generic
        # extension store (_ext.route -> _generic_ext), which would otherwise accept any body and store it verbatim (no query/rule validation).
        return await _handle_core_arm(request, method, rest, base)
    if method in ("PUT", "PATCH", "DELETE", "POST"):
        _lk = _ext.lock_conflict(_state, _ext.target_id(sub, rg, after), method)
        if _lk:
            return JSONResponse(status_code=_lk["status"], content=_lk["body"])
    _xpayload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    _pip_write = len(after) == 3 and after[0].lower() == "microsoft.network" and after[1].lower() == "publicipaddresses"
    if _pip_write and method in ("PUT", "PATCH"):
        # DDoS settings on a public IP are validated by core/azure_netsvc_core BEFORE the ext store owns the write (as the core ARM engine does)
        from core import azure_netsvc_core as _netsvc
        _bad = _netsvc.validate(_state, "Microsoft.Network/publicIPAddresses", "", _xpayload, None, sub, rg)
        if _bad:
            return JSONResponse(status_code=_bad["status"], content=_bad["body"])
    _x = _ext.route(_state, method, sub, rg, after, _xpayload,
                    dict(request.query_params), executor=_vm_run_executor, blob=_ArmBlobHook())
    if _x is not None:
        if _pip_write and method != "GET" and _x["status"] < 300:
            from core import azure_netsvc_core as _netsvc
            _prec = _state.get(_canonical_id(sub, rg, ["Microsoft.Network", "publicIPAddresses"], [after[2]]).lower())
            if _prec is not None:
                _netsvc.after_put(_state, _prec, _xpayload or {}, None)   # DDoS plan attachment + protection state
            else:
                _netsvc._sync_ddos_attachments(_state)
        if method != "GET" and _x["status"] < 300 and _x.get("scope"):
            _record_usage(f"azure.{method.lower()}", {"type": _x["type"], "name": _x["name"],
                                                       "resource_id": _x["scope"]})
        _xh = dict(_x.get("headers") or {})
        if after[0].lower() == "microsoft.insights" and method == "PUT" and _x["status"] == 201:
            _x["status"] = 200            # Application Insights components are a sync 200 PUT in real ARM (endurance F419)
        if after[0].lower() == "microsoft.web" and method == "PUT" and _x["status"] == 201 and not _xh:
            # App Service plans / sites: CreateOrUpdate is an LRO answering 200/202, never a bare 201 (endurance F415)
            _x["status"] = 200
            _xh.update(_lro_headers(base, _make_operation(_x["scope"] or "/", method), request.query_params.get("api-version") or "2024-04-01"))
        if (after[0].lower() == "microsoft.network" and method == "PUT" and _x["status"] < 300
                and _x.get("scope") and not any(k.lower() in ("azure-asyncoperation", "location") for k in _xh)):
            # real ARM: Network child writes (subnets, rules, ...) are LROs; without the header the SDK
            # falls back to a 10 s default poll interval (endurance F401)
            _xh.update(_lro_headers(base, _make_operation(_x["scope"], method), request.query_params.get("api-version") or "2023-01-01"))
        if _x["body"] is None:
            return Response(status_code=_x["status"], headers=_xh)
        return JSONResponse(status_code=_x["status"], content=_x["body"], headers=_xh)

    if (len(after) >= 4 and after[0].lower() == "microsoft.keyvault" and after[1].lower() == "locations"
            and after[3].lower() == "deletedvaults"):
        # soft-deleted vaults: a vault delete here is immediate (nothing is retained), so GET is 404 and purge is an accepted no-op (endurance F428)
        if method == "POST" and len(after) == 6 and after[5].lower() == "purge":
            return Response(status_code=202, headers=_lro_headers(base, _make_operation(f"/subscriptions/{sub}/providers/Microsoft.KeyVault/locations/{after[2]}/deletedVaults/{after[4]}", "POST"),
                                                                  request.query_params.get("api-version") or "2023-07-01"))
        if method == "GET" and len(after) == 5:
            return _error(404, "ResourceNotFound", f"The deleted vault '{after[4]}' was not found.")
    if (method == "POST" and len(after) == 2 and after[1].lower() == "checknameavailability"
            and after[0].lower() not in _OWN_NAME_CHECK_NAMESPACES):
        return JSONResponse({"nameAvailable": True, "reason": "", "message": ""})    # azurerm checks names before creating Web apps etc. (endurance F417)
    if method == "GET" and len(after) == 2 and after[0].lower() == "microsoft.operationalinsights" and after[1].lower() == "deletedworkspaces":
        return JSONResponse({"value": []})      # soft-deleted workspaces list (azurerm checks before creating a workspace) (endurance F416)
    namespace = after[0]
    # after = [ns, type, name?, childType?, childName?, ...]
    chain = after[1:]
    # Split into (type_chain, names): types at even positions, names at odd.
    type_chain = [namespace]
    names: list[str] = []
    for i, token in enumerate(chain):
        if i % 2 == 0:
            type_chain.append(token)
        else:
            names.append(token)
    is_collection = (len(chain) % 2 == 1)  # ends on a type → LIST

    # Microsoft.Authorization extension resources scoped to ANY resource
    # (.../{type}/{name}/providers/Microsoft.Authorization/roleAssignments|roleDefinitions|
    # checkAccess|locks): the shared core ARM engine's one RBAC/lock engine (a resource's Access
    # control (IAM) blade lists the assignments at its own scope plus inherited ones).
    lowc = [c.lower() for c in chain]
    for i in range(1, len(lowc) - 1):
        if lowc[i] == "providers" and lowc[i + 1] in ("microsoft.authorization", "microsoft.security", "microsoft.resourcehealth", "microsoft.eventgrid", "microsoft.quota") and i % 2 == 0:
            return await _handle_core_arm(request, method, rest, base)
    if namespace.lower() == "microsoft.eventgrid" and chain and chain[0].lower() == "eventsubscriptions":   # RG / subscription scope
        return await _handle_core_arm(request, method, rest, base)

    # v4 AZ-08: Azure Files shares (storageAccounts/{sa}/fileServices/default/shares/...) live in the shared core
    # engine (core/azure_files_core.py) over this same _state.
    if namespace.lower() == "microsoft.storage":
        from core import azure_files_core as _files_probe
        if _files_probe.handles(namespace, chain):
            return await _handle_core_arm(request, method, rest, base)

    # Microsoft.Compute/.../vmSizes (azure.vms.size): a derived read (location- or VM-scoped),
    # not a RESOURCE_CATALOG-stored resource — served by the shared core ARM engine, same as
    # the Microsoft.ContainerRegistry/AKS "core knows it, this catalog doesn't" path below.
    if namespace.lower() == "microsoft.compute" and chain and chain[-1].lower() == "vmsizes":
        return await _handle_core_arm(request, method, rest, base)

    # Microsoft.AppConfiguration: a dedicated engine (core/azure_appconfiguration_core.py) owns the
    # store / key-value / replica semantics; the ARM store below is its resource map.
    if namespace.lower() == "microsoft.appconfiguration":
        return await _handle_appconfiguration(request, method, sub, rg, chain, names, base)

    if namespace.lower() == "microsoft.network":
        from core import azure_dns_core as _dns_probe
        if _dns_probe.handles(chain):
            return await _handle_dns(request, method, sub, rg, chain, names, base)

    if namespace.lower() == "microsoft.insights" and chain and chain[0].lower() in ("diagnosticsettings", "diagnosticsettingscategories"):
        return await _handle_core_arm(request, method, rest, base)   # subscription-scope Activity log export (shared core engine)

    if (namespace.lower() == "microsoft.insights" and len(chain) == 3 and chain[0].lower() == "components"
            and chain[2].lower() == "currentbillingfeatures" and method in ("GET", "PUT")):
        # App Insights billing features (azurerm reads them after creating a component) (endurance F421)
        return JSONResponse({"DataVolumeCap": {"Cap": 100, "ResetTime": 0, "WarningThreshold": 90,
                                               "StopSendNotificationWhenHitThreshold": False, "StopSendNotificationWhenHitCap": False},
                             "CurrentBillingFeatures": ["Basic"]})
    if namespace.lower() == "microsoft.insights":
        from core import azure_monitor_core as _mon_probe
        if _mon_probe.handles(chain):
            return await _handle_monitor(request, method, sub, rg, chain, names, base)

    if namespace.lower() == "microsoft.operationalinsights":
        from core import azure_operationalinsights_core as _oi_probe
        if _oi_probe.handles(chain):
            return await _handle_operationalinsights(request, method, sub, rg, chain, names, base)

    # Microsoft.EventGrid/topics/{t}/providers/Microsoft.EventGrid/eventSubscriptions/{name}:
    # a real ARM extension resource (re-enters "providers" instead of alternating type/name,
    # same shape as the Authorization/Security reentry above) — the shared core ARM engine's
    # azure_eventgrid_core.py owns it, over this SAME offline _state, so event subscriptions
    # round-trip offline too, not just on Nano/dev_server.
    if namespace.lower() == "microsoft.eventgrid":
        from core import azure_eventgrid_core as _eg_probe
        if _eg_probe.handles(chain):
            return await _handle_core_arm(request, method, rest, base)

    if namespace.lower() == "microsoft.cognitiveservices":
        return await _handle_cognitiveservices(request, method, sub, rg, chain, names, base)

    # Microsoft.CostManagement (cost query, alerts, exports) / Microsoft.Consumption
    # (budgets): core/azure_cost_core.py owns both namespaces over this same _state —
    # sub/RG scoped, no per-resource-group catalog entry (real Cost Management has none).
    if namespace.lower() == "microsoft.costmanagement":
        return await _handle_costmanagement(request, method, sub, rg, chain, base)
    if namespace.lower() == "microsoft.consumption":
        return await _handle_consumption(request, method, sub, rg, chain, base)
    if namespace.lower() == "microsoft.billingbenefits":
        return await _handle_billingbenefits(request, method, sub, chain, base)
    if namespace.lower() == "microsoft.capacity":
        return await _handle_capacity(request, method, sub, chain, base)

    # Microsoft.Web (App Service: web apps + function apps by `kind`, App Service plans): a
    # dedicated engine (core/azure_webapp_core.py) owns the semantics and writes the Activity
    # log rows the Microsoft.Insights eventtypes feed reads back; the ARM store is its map.
    if namespace.lower() == "microsoft.web":
        return await _handle_webapp(request, method, sub, rg, chain, names, base)

    top = _BY_TYPE.get((namespace.lower(), type_chain[1].lower()))
    if top is None and _core_arm_handles(namespace, type_chain[1]):
        # v4 C0f — ONE ARM engine: any resource type the shared core ARM engine
        # (core/azure_arm_core.AzureArm, what Nano serves) knows but this offline catalog does
        # not — Microsoft.ContainerRegistry, Microsoft.ContainerService (AKS), and every
        # future v4 service added to core/azure_arm_data.CATALOG — is served by THAT engine
        # over this same space-scoped `_state`, so offline never drifts behind Nano again.
        return await _handle_core_arm(request, method, rest, base)
    if top is None:
        # Not a catalog type: the core engine also serves paths that aren't resource types at all
        # (Microsoft.Features, Microsoft.PolicyInsights, Microsoft.Billing, locations/*/usages, …),
        # and answers with the native error when it doesn't know one either. One ARM engine.
        return await _handle_core_arm(request, method, rest, base)

    # Microsoft.App (Container Apps): a dedicated engine (core/azure_app_core.py) owns the
    # environment/app/revision/job semantics; the ARM store below is its resource map.
    if namespace.lower() == "microsoft.app":
        return await _handle_app(request, method, sub, rg, chain, names, base)

    # POST action verbs (listKeys, regenerateKey, listConnectionStrings, …):
    # the trailing type segment is the action, names[-1] the target resource.
    if method == "POST" and is_collection and len(type_chain) >= 3 and names:
        # Compute the parent resource's canonical id (drop the action segment)
        # so action handlers can locate the record they're operating on.
        parent_rid = _canonical_id(sub, rg, type_chain[:-1], names)
        # Cosmos DB (keys, failoverPriorityChange), ACR credentials and deployment
        # cancel/redeploy are the shared core engine's (what Nano serves); VM power actions
        # stay here (they drive the real runtime).
        if type_chain[0].lower() in ("microsoft.documentdb", "microsoft.containerregistry", "microsoft.resources",
                                     "microsoft.apimanagement") or (
                type_chain[0].lower() == "microsoft.sql" and type_chain[-1].lower() in ("export", "import")) or (
                type_chain[0].lower() == "microsoft.storage" and len(type_chain) == 3
                and type_chain[1].lower() == "storageaccounts" and type_chain[-1].lower() in ("listkeys", "regeneratekey")):
            # (Microsoft.Sql database export/import: the .bacpac goes to the appliance's OWN Blob store)
            payload = await _safe_json(request)
            out = core_arm()._arm_action(type_chain[-1].lower(), type_chain, names[-1], parent_rid,
                                         payload, sub=sub, rg=rg)
            return JSONResponse(status_code=out.get("status", 200), content=out.get("body"),
                                headers=out.get("headers") or None)
        return _arm_action(type_chain[-1].lower(), type_chain, names[-1], parent_rid)

    full_type = "/".join(type_chain)
    if is_collection:
        if method != "GET":
            return _error(405, "MethodNotAllowed", "Collection supports GET only.")
        # Nested child collections (service/{s}/apis, registries/{r}/webhooks, …) are scoped
        # to their parent instance — the shared core engine's list (same parent_prefix rule).
        parent_prefix = _canonical_id(sub, rg, type_chain[:-1], names).lower() + "/" if len(type_chain) > 2 else None
        out = core_arm()._list(sub, rg, full_type, parent_prefix)
        return JSONResponse(status_code=out["status"], content=out["body"])

    rid = _canonical_id(sub, rg, type_chain, names)
    key = rid.lower()
    leaf_name = names[-1]

    api_version = request.query_params.get("api-version") or top.get("api_version") or "2023-01-01"
    lro = _is_lro_type(namespace, type_chain)

    if method == "GET":
        rec = _state.get(key)
        if not rec:
            rec = _apim_default_policy(type_chain, names, _state, rid) or _singleton_default(type_chain, names, rid)
        if not rec:
            return _error(404, "ResourceNotFound", f"Resource '{rid}' not found.")
        _ext.after_upsert(_state, rec)
        _v = _view(rec)
        if full_type.lower() == _ext.VM_T and "instanceview" in str(request.query_params.get("$expand") or "").lower():
            from core import azure_compute_disks_vm as _vmd
            _v = _vmd.with_instance_view(_v, rec, lambda r: _ext.instance_view(r, _vm_run_executor))
        return JSONResponse(_v)
    if method in ("PUT", "PATCH"):
        payload = await _safe_json(request)
        if full_type.lower() == "microsoft.compute/virtualmachines":
            from core import azure_compute_disks_vm as _vmd
            _pwbad = _vmd.validate_password(payload)
            if _pwbad:
                return JSONResponse(status_code=_pwbad["status"], content=_pwbad["body"])
        # Host-budget gate for Azure VMs (clamp 30%-50% of host CPU+RAM). Run
        # BEFORE _upsert so over-budget creates don't leave dangling metadata.
        # Only on new-create (key not in _state) so updates aren't double-billed.
        if (method == "PUT" and full_type.lower() == "microsoft.compute/virtualmachines"
                and key not in _state):
            vm_size = ""
            props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
            hw = props.get("hardwareProfile") if isinstance(props, dict) and isinstance(props.get("hardwareProfile"), dict) else {}
            if isinstance(hw, dict):
                vm_size = str(hw.get("vmSize") or "")
            try:
                from server import _check_budget_for_launch, _disk_preflight
                _check_budget_for_launch(vm_size, "azure")  # raises HTTPException(403)
                # Disk pre-flight: same 507 gate the EC2 + GCE paths use.
                # Azure VM hardware profiles don't surface storage_gb at
                # this layer, so we pass None — the helper uses the
                # default rootfs estimate.
                _disk_preflight(None)
            except Exception as exc:
                # Re-raise HTTPException; surface other failures as 500.
                if isinstance(exc, HTTPException):
                    raise
                raise HTTPException(status_code=500, detail=f"budget check failed: {exc}")
        # Tier quantity-cap gate — runs before the upsert so an over-cap create
        # doesn't leave a half-created record. ONLY enforced on first-time
        # creates (key not already in _state) so PATCH/repeat-PUT updates
        # don't get blocked.
        if key not in _state and method == "PUT":
            try:
                import server as _srv_qty
                _enforce_azure_quantity_cap(_srv_qty, full_type, method)
            except HTTPException:
                raise
            except Exception:
                pass
        # Tier size-cap gate for Azure VMs — parity with EC2 + GCE.
        # Free=small (≤B1s/B2s); Student=medium; Developer=large; Enterprise=huge.
        if (method == "PUT" and key not in _state
                and full_type.lower() == "microsoft.compute/virtualmachines"):
            try:
                from core.app_context import enforce_size_cap
                vm_size = ""
                props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
                hw = props.get("hardwareProfile") if isinstance(props, dict) and isinstance(props.get("hardwareProfile"), dict) else {}
                if isinstance(hw, dict):
                    vm_size = str(hw.get("vmSize") or "")
                if vm_size:
                    enforce_size_cap("vm", "azure", vm_size)
            except HTTPException:
                raise
            except Exception:
                pass
        if (method == "PUT" and key not in _state
                and full_type.lower() == "microsoft.compute/virtualmachines"):
            try:   # mesh: AllocationFailed (409) before the VM record exists
                import server as _s
                _hw = ((payload.get("properties") or {}).get("hardwareProfile") or {}) if isinstance(payload.get("properties"), dict) else {}
                _s._mesh_capacity_precheck("azure", str(_hw.get("vmSize") or "") if isinstance(_hw, dict) else "", 1,
                                              str(payload.get("location") or "-"))
            except Exception as _bexc:
                if _bexc.__class__.__name__ != "MeshCapacityError":
                    raise
                return JSONResponse(status_code=_bexc.status, content={"error": {"code": _bexc.code, "message": _bexc.message}})
        if (method in ("PUT", "PATCH") and key in _state
                and full_type.lower() == "microsoft.compute/virtualmachines"):
            try:   # mesh: a resize must fit the budget too (AllocationFailed 409); atomic, replaces this VM's own share
                import server as _s
                _hw = ((payload.get("properties") or {}).get("hardwareProfile") or {}) if isinstance(payload.get("properties"), dict) else {}
                _size = str(_hw.get("vmSize") or "") if isinstance(_hw, dict) else ""
                if _size:
                    _s._mesh_resize_azure_vm(_state[key], _size)
            except Exception as _bexc:
                if _bexc.__class__.__name__ != "MeshCapacityError":
                    raise
                return JSONResponse(status_code=_bexc.status, content={"error": {"code": _bexc.code, "message": _bexc.message}})
        from core import azure_arm_ext_core as _ext
        _bad = _ext.validate_write(_state, rid, full_type, payload)
        if _bad:
            return JSONResponse(status_code=_bad["status"], content=_bad["body"])
        blocked = _core_lock_block(rid, full_type, for_delete=False)   # ReadOnly locks (same types as the core)
        if blocked is not None:
            return blocked
        blocked = _core_create_block(sub, rg, full_type, key, payload)   # assigned policies + quotas
        if blocked is not None:
            return blocked
        from core import azure_netsvc_core as _netsvc
        _net_prev = _state.get(key)
        if _netsvc.handles(full_type):   # Azure Firewall / policies, WAF policies, DDoS, private endpoints, vnets: the shared network-security validators
            _nb = _netsvc.validate(_state, full_type, rid, payload, _net_prev, sub, rg)
            if _nb:
                return JSONResponse(status_code=_nb["status"], content=_nb["body"])
        if full_type.lower() == "microsoft.storage/storageaccounts" and method in ("PUT", "PATCH"):
            from core import azure_files_core as _fx
            _fe = _fx.validate_account(_state.get(key), payload)
            if _fe:
                return JSONResponse(status_code=400, content=_fe)
        _new_vault = full_type.lower() == "microsoft.keyvault/vaults" and key not in _state
        _existed = key in _state
        resp = _upsert(rid, key, full_type, leaf_name, top, payload, base, patch=(method == "PATCH"))
        if _netsvc.handles(full_type) and key in _state and resp.status_code < 300:
            _netsvc.after_put(_state, _state[key], payload, _net_prev)   # attachments, derived protection state (core parity)
            resp = JSONResponse(status_code=resp.status_code, content=_view(_state[key]))
        if full_type.lower() == _ext.VM_T and key in _state:
            _ext.after_vm_upsert(_state, _state[key])
            from core import azure_compute_disks_vm as _vmd
            _vmd.ensure_vm_disks(_state, _state[key])   # OS/data disks are real Microsoft.Compute/disks resources
        if _new_vault and key in _state:   # the creator gets data-plane access, as on the core engine + Nano
            from core.azure_arm_core import grant_vault_creator
            grant_vault_creator(_state, _state[key], rid, sub, rg)
            import json as _json
            _body = _json.loads(resp.body)
            _body.setdefault("properties", {})["accessPolicies"] = _state[key]["properties"].get("accessPolicies", [])
            resp = JSONResponse(status_code=resp.status_code, content=_body)
        if full_type.lower() == "microsoft.storage/storageaccounts" and key in _state:   # route-specific endpoints (core parity)
            from core import azure_storage_ext_core as _sx
            _sx.apply_endpoints(_state[key])
            import json as _json2
            _b2 = _json2.loads(resp.body)
            _b2.setdefault("properties", {})["primaryEndpoints"] = _state[key]["properties"].get("primaryEndpoints", {})
            resp = JSONResponse(status_code=resp.status_code, content=_b2)
        # Data-plane provisioning hooks (real Postgres for SQL, etc.).
        _provision_on_create(full_type, _state.get(key), base)
        if resp.status_code == 201 and ((len(type_chain) > 2 and (leaf_name.lower() in ("default", "current") or namespace.lower() == "microsoft.servicebus"))
                                        or namespace.lower() == "microsoft.insights"):
            resp.status_code = 200      # singleton settings children are sync 200 in real ARM; the SDKs reject 201 (endurance F408)
        if lro:
            # Generated SDK LRO create methods accept only a subset of 2xx for
            # the initial response (armstorage→{200,202}, armcompute→{200,201});
            # 200 is the common intersection. 201 breaks armstorage.
            resp.status_code = 201 if (namespace.lower() == "microsoft.eventgrid" and not _existed) else 200   # EventGrid CreateOrUpdate wants 201 (endurance F413)
            op_id = _make_operation(rid, method)
            for hk, hv in _lro_headers(base, op_id, api_version).items():
                resp.headers[hk] = hv
        # resource_id makes per-resource activity filtering in the SPA possible.
        _record_usage(f"azure.{method.lower()}", {"type": full_type, "name": leaf_name, "resource_id": rid})
        _cloudsim_sync_arm_service(full_type, rid, leaf_name, str(payload.get("location") or DEFAULT_LOCATION), action="upsert")
        _record_arm_activity(rid, f"{full_type}/write", sub)
        return resp
    if method == "DELETE":
        _dr = _state.get(key)
        if _dr is not None and not full_type.lower().startswith("microsoft.authorization/"):
            try:   # Azure Policy denyAction(delete): the core engine's own check (core/azure_policy_ext_core.delete_denied)
                from core import azure_policy_ext_core as _pext
                _dm = _pext.delete_denied(_state, sub, _dr, core_arm()._policy_assignments_for(sub, rg))
            except Exception:
                _dm = None
            if _dm:
                return _error(403, "RequestDisallowedByPolicy", _dm)
        blocked = _core_lock_block(rid, full_type, for_delete=True)    # CanNotDelete / ReadOnly locks
        if blocked is not None:
            return blocked
        _sb_kids = ([r for k, r in list(_state.items()) if k.startswith(key + "/") and isinstance(r, dict)
                     and "microsoft.servicebus/" in str(r.get("_type") or "").lower()]
                    if full_type.lower() == "microsoft.servicebus/namespaces" else [])
        from core import azure_netsvc_core as _netsvc
        if _state.get(key) is not None:
            _nb = _netsvc.before_delete(_state, _state[key])   # e.g. a DDoS plan / firewall policy still in use -> 400 (core parity)
            if _nb:
                return JSONResponse(status_code=_nb["status"], content=_nb["body"])
        rec = _state.pop(key, None)
        if rec is not None:
            _netsvc.on_delete(_state, rec)
        _ext.on_delete(_state, rec)
        for _kid in _sb_kids:      # deleting a namespace deletes its entities
            _deprovision_on_delete(str(_kid.get("_type") or ""), _kid)
        _deprovision_on_delete(full_type, rec)
        if rec is not None and full_type.lower() == _ext.VM_T:
            from core import azure_compute_disks_vm as _vmd
            _vmd.delete_vm_disks(_state, rec)
        if rec is not None:
            _record_usage("azure.delete", {"type": full_type, "name": leaf_name, "resource_id": rid})
            _cloudsim_sync_arm_service(full_type, rid, leaf_name, str((rec or {}).get("location") or DEFAULT_LOCATION), action="delete")
            _record_arm_activity(rid, f"{full_type}/delete", sub)
        # Terminal success with NO async header: compatible with both sync
        # Delete clients (storage/functionapp expect 200/204) and BeginDelete
        # pollers (a header-less terminal status = immediately complete). The
        # create path above carries the Azure-AsyncOperation header that
        # exercises real LRO polling.
        if rec is not None and namespace.lower() in ("microsoft.documentdb", "microsoft.eventgrid"):
            # Cosmos / EventGrid DELETE is an LRO (202 + operation headers); a header-less 200 is an SDK error (endurance F412)
            return Response(status_code=202, headers=_lro_headers(base, _make_operation(rid, method), api_version))
        return Response(status_code=200 if rec is not None else 204)
    return _error(405, "MethodNotAllowed", f"{method} not allowed.")


async def _handle_appconfiguration(request: Request, method: str, sub: str, rg: str | None, chain: list[str],
                                   names: list[str], base: str) -> JSONResponse:
    from core import azure_appconfiguration_core as _ac
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _ac.dispatch(_state, method, sub, rg, chain, names, payload, dict(request.query_params), base=base)
    api_version = request.query_params.get("api-version") or _ac.API_VERSION
    resp = JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])
    if r["lro"] and r["status"] < 300:
        resp.status_code = 200 if r["status"] == 201 else r["status"]
        for hk, hv in _lro_headers(base, _make_operation(r["rid"], method), api_version).items():
            resp.headers[hk] = hv
    if r["status"] < 300 and r["verb"] in ("put", "patch", "delete") and r["rid"] and len(chain) == 2:
        _record_usage(f"azure.{r['verb']}", {"type": "Microsoft.AppConfiguration/" + chain[0], "name": r["rid"].rsplit("/", 1)[-1],
                                             "resource_id": r["rid"]})
        _record_arm_activity(r["rid"], ("Microsoft.AppConfiguration/" + chain[0]) + ("/delete" if r["verb"] == "delete" else "/write"), sub)   # Activity log (offline parity with Nano)
    return resp


async def _handle_dns(request: Request, method: str, sub: str, rg: str | None, chain: list[str],
                      names: list[str], base: str) -> JSONResponse:
    from core import azure_dns_core as _dn
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _dn.dispatch(_state, method, sub, rg, chain, names, payload, dict(request.query_params), base=base)
    api_version = request.query_params.get("api-version") or _dn.API_VERSION
    resp = JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])
    if r["lro"] and r["status"] < 300:
        for hk, hv in _lro_headers(base, _make_operation(r["rid"], method), api_version).items():
            resp.headers[hk] = hv
    if r["status"] < 300 and r["verb"] in ("put", "patch", "delete") and r["rid"] and len(chain) == 2:
        _record_usage(f"azure.{r['verb']}", {"type": "Microsoft.Network/dnsZones", "name": r["rid"].rsplit("/", 1)[-1],
                                             "resource_id": r["rid"]})
        _record_arm_activity(r["rid"], ("Microsoft.Network/dnsZones") + ("/delete" if r["verb"] == "delete" else "/write"), sub)   # Activity log (offline parity with Nano)
    return resp


async def _handle_monitor(request: Request, method: str, sub: str, rg: str | None, chain: list[str],
                          names: list[str], base: str) -> JSONResponse:
    from core import azure_monitor_core as _mo
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _mo.dispatch(_state, method, sub, rg, chain, names, payload, dict(request.query_params), base=base)
    resp = JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])
    for hk, hv in r["headers"].items():
        resp.headers[hk] = hv
    if r["status"] < 300 and r["verb"] in ("put", "patch", "delete") and r["rid"] and len(chain) == 2:
        _record_usage(f"azure.{r['verb']}", {"type": "Microsoft.Insights/" + chain[0], "name": r["rid"].rsplit("/", 1)[-1],
                                             "resource_id": r["rid"]})
        _record_arm_activity(r["rid"], ("Microsoft.Insights/" + chain[0]) + ("/delete" if r["verb"] == "delete" else "/write"), sub)   # Activity log (offline parity with Nano)
    if resp.status_code == 201 and chain[0].lower() == "components":
        resp.status_code = 200      # App Insights components: sync 200 PUT (endurance F419)
    return resp


async def _handle_operationalinsights(request: Request, method: str, sub: str, rg: str | None, chain: list[str],
                                      names: list[str], base: str) -> JSONResponse:
    from core import azure_operationalinsights_core as _oi
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    q = dict(request.query_params)
    for hk, hv in request.headers.items():      # simulated-client declaration (core/azure_netaccess.py) reaches the data plane
        if hk.lower().startswith("x-vyomi-") and hk.lower() not in q:
            q[hk.lower()] = hv
    if method == "POST" and len(chain) >= 3 and chain[2].lower() in ("api", "datacollectionrules"):
        try:                                  # data plane bodies are JSON arrays; Log-Type is a header
            payload = await request.json()
        except Exception:
            payload = {}
        for hk, qk in (("log-type", "logType"), ("time-generated-field", "time-generated-field")):
            if request.headers.get(hk) and qk not in q:
                q[qk] = request.headers[hk]
    from core import azure_blob_core as _bm
    try:
        from core.appliance_stores import az_blob_store as _abs
        _bs = _abs()
    except Exception:
        _bs = None
    r = _oi.dispatch(_state, method, sub, rg, chain, names, payload, q, base=base, blob_store=_bs, blob_mod=_bm)
    api_version = request.query_params.get("api-version") or _oi.API_VERSION
    resp = JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])
    if r["lro"] and r["status"] < 300:
        for hk, hv in _lro_headers(base, _make_operation(r["rid"], method), api_version).items():
            resp.headers[hk] = hv
    if r["status"] < 300 and r["verb"] in ("put", "patch", "delete") and r["rid"] and len(chain) == 2:
        _record_usage(f"azure.{r['verb']}", {"type": "Microsoft.OperationalInsights/workspaces", "name": r["rid"].rsplit("/", 1)[-1],
                                             "resource_id": r["rid"]})
        _record_arm_activity(r["rid"], ("Microsoft.OperationalInsights/workspaces") + ("/delete" if r["verb"] == "delete" else "/write"), sub)   # Activity log (offline parity with Nano)
    return resp


async def _handle_costmanagement(request: Request, method: str, sub: str, rg: str | None,
                                 chain: list[str], base: str) -> JSONResponse:
    from core import azure_cost_core as _cm
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _cm.dispatch_costmanagement(_state, method, sub, rg, chain, payload, dict(request.query_params), base=base)
    return JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])


async def _handle_consumption(request: Request, method: str, sub: str, rg: str | None,
                              chain: list[str], base: str) -> JSONResponse:
    from core import azure_cost_core as _cm
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _cm.dispatch_consumption(_state, method, sub, rg, chain, payload, dict(request.query_params), base=base)
    return JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])


async def _handle_billingbenefits(request: Request, method: str, sub: str,
                                  chain: list[str], base: str) -> JSONResponse:
    from core import azure_cost_core as _cm
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _cm.dispatch_billingbenefits(_state, method, sub, chain, payload, dict(request.query_params), base=base)
    return JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])


async def _handle_capacity(request: Request, method: str, sub: str,
                           chain: list[str], base: str) -> JSONResponse:
    from core import azure_cost_core as _cm
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _cm.dispatch_capacity(_state, method, sub, chain, payload, dict(request.query_params), base=base)
    return JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])


async def _handle_cognitiveservices(request: Request, method: str, sub: str, rg: str | None, chain: list[str],
                                    names: list[str], base: str) -> JSONResponse:
    from core import azure_cognitiveservices_core as _cs
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    _cq = dict(request.query_params)
    for hk, hv in request.headers.items():      # simulated-client declaration (core/azure_netaccess.py)
        if hk.lower().startswith("x-vyomi-") and hk.lower() not in _cq:
            _cq[hk.lower()] = hv
    r = _cs.dispatch(_state, method, sub, rg, chain, names, payload, _cq, base=base)
    api_version = request.query_params.get("api-version") or _cs.API_VERSION
    resp = JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])
    if r["lro"] and r["status"] < 300:
        resp.status_code = 200 if r["status"] == 201 else r["status"]
        for hk, hv in _lro_headers(base, _make_operation(r["rid"], method), api_version).items():
            resp.headers[hk] = hv
    if r["status"] < 300 and r["verb"] in ("put", "patch", "delete") and r["rid"] and len(chain) == 2:
        _record_usage(f"azure.{r['verb']}", {"type": "Microsoft.CognitiveServices/" + chain[0], "name": r["rid"].rsplit("/", 1)[-1],
                                             "resource_id": r["rid"]})
        _record_arm_activity(r["rid"], ("Microsoft.CognitiveServices/" + chain[0]) + ("/delete" if r["verb"] == "delete" else "/write"), sub)   # Activity log (offline parity with Nano)
    return resp


def _decorate_app_urls(body, base: str) -> None:
    """Container Apps: the app FQDN does not resolve on this machine, so each app resource also carries the URL the simulator serves
    its ingress on (routes/azure_containerapps_ingress.py): properties.vyomiIngressUrl."""
    if isinstance(body, dict):
        if str(body.get("type", "")).lower() == "microsoft.app/containerapps" and isinstance(body.get("properties"), dict) and body.get("name"):
            body["properties"]["vyomiIngressUrl"] = f"{base.rstrip('/')}/azure-data/containerapps/{body['name']}/"
        for v in body.get("value", []) if isinstance(body.get("value"), list) else []:
            _decorate_app_urls(v, base)


async def _handle_app(request: Request, method: str, sub: str, rg: str | None, chain: list[str],
                      names: list[str], base: str) -> JSONResponse:
    from core import azure_app_core as _app
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _app.dispatch(_state, method, sub, rg, chain, names, payload, dict(request.query_params))
    if r.get("body") is not None and chain and chain[0].lower() == "containerapps":
        _decorate_app_urls(r["body"], base)
    api_version = request.query_params.get("api-version") or _app.API_VERSION
    resp = JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])
    if r["lro"] and r["status"] < 300:
        resp.status_code = 200 if r["status"] == 201 else r["status"]   # armappcontainers accepts 200/202 on create
        result = r["body"] if r["verb"] == "start" and chain[0].lower() == "jobs" else None
        for hk, hv in _lro_headers(base, _make_operation(r["rid"], method, result), api_version).items():
            resp.headers[hk] = hv
    if r["status"] < 300 and r["verb"] in ("put", "patch", "delete", "start", "stop") and r["rid"]:
        _record_usage(f"azure.{r['verb']}", {"type": "Microsoft.App/" + chain[0], "name": r["rid"].rsplit("/", 1)[-1],
                                             "resource_id": r["rid"]})
        _record_arm_activity(r["rid"], ("Microsoft.App/" + chain[0]) + ("/delete" if r["verb"] == "delete" else "/write"), sub)   # Activity log (offline parity with Nano)
    return resp


def _core_arm_handles(namespace: str, top_type: str) -> bool:
    """True when the shared core ARM engine's catalog knows `namespace/top_type`."""
    try:
        from core.azure_arm_data import CATALOG as _core_catalog
    except Exception:
        return False
    key = (namespace.lower(), (top_type or "").lower())
    return any((c["namespace"].lower(), c["type"].lower()) == key for c in _core_catalog)


def _core_lock_block(rid: str, full_type: str, for_delete: bool):
    """Microsoft.Authorization/locks enforcement for writes served by this offline catalog —
    the core ARM engine's own rule (same resource types it enforces for, e.g. Event Grid topics,
    Service Bus), so a lock behaves the same offline and on Nano. A 409 ScopeLocked response,
    or None when the write may proceed."""
    try:
        out = core_arm()._lock_block(rid, full_type, for_delete)
    except Exception:
        return None
    if not out:
        return None
    return JSONResponse(status_code=out.get("status", 409), content=out.get("body"))


def _core_create_block(sub: str, rg, full_type: str, key: str, payload: dict):
    """Assigned Azure Policy (allowed locations, …) and subscription quotas for writes served by
    this offline catalog: the core ARM engine's own checks, so they behave the same as on Nano."""
    try:
        arm = core_arm()
        out = arm._policy_block(sub, rg, full_type, payload, key.rsplit("/", 1)[-1], _state.get(key)) or arm._quota_block(sub, full_type, key, payload)
    except Exception:
        return None
    if not out:
        return None
    return JSONResponse(status_code=out.get("status", 403), content=out.get("body"))


def _record_arm_activity(rid: str, operation_name: str, sub: str) -> None:
    """Activity-log row for a write served by this offline catalog — the same
    Microsoft.Insights/eventtypes record the core ARM engine writes for its own types (the
    Activity log blades and Log Analytics' AzureActivity table read these back)."""
    try:
        core_arm()._record_activity(rid, operation_name, sub)
    except Exception:
        pass


def _eventgrid_webhook_exchange(url: str, body: bytes, headers: dict):
    """POST an Event Grid delivery to a WebHook and return (status, response body) — loopback / private-network targets only
    (the appliance never reaches the internet)."""
    import ipaddress, socket, urllib.error, urllib.request
    from urllib.parse import urlsplit
    host = urlsplit(url).hostname or ""
    try:
        ip = ipaddress.ip_address(socket.gethostbyname(host))
    except Exception:
        return 0, b""
    if not (ip.is_loopback or ip.is_private):
        return 0, b""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:   # noqa: S310 - restricted above
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def _eventgrid_webhook_post(url: str, body: bytes, headers: dict) -> int:
    return _eventgrid_webhook_exchange(url, body, headers)[0]


def _eventgrid_function_invoke(app: str, fn: str, method: str, batch) -> bool:
    """Event Grid AzureFunction destination / EventGrid-trigger webhook: run the Function App's deployed code with the event batch
    (the same executor the /azure-data/functions invoke route uses)."""
    from core import azure_dataplane as _dp
    out = _dp.run_function_sync(app, fn, method, batch) or {}
    if "status" in out and isinstance(out["status"], int):
        return 200 <= out["status"] < 300
    return bool(out.get("ok", out.get("status") == "SUCCESS"))


def core_arm():
    """The shared core ARM engine bound to the offline ARM state (space-scoped proxy) and
    the offline LRO operation store — so its writes are the same records every other offline
    ARM consumer (resource-group lists, inventory, locks, activity log) reads."""
    from core.azure_arm_core import AzureArm
    arm = AzureArm()
    try:                                  # CMK key lookups consult the Key Vault keys data-plane store
        from core import azure_cfgext_core as _cfgext, appliance_stores as _aps
        _cfgext.bind_key_store(_aps.az_kv_keys_store)
        from core import azure_eventgrid_core as _eg
        _eg.bind_destinations(_aps.az_queue_store, _eventgrid_webhook_post, sb_store=_aps.az_servicebus_store,
                          function_invoke=_eventgrid_function_invoke, webhook_exchange=_eventgrid_webhook_exchange)   # StorageQueue + WebHook (+ handshake) + AzureFunction + Service Bus
    except Exception:
        pass
    arm.state = _state
    arm.operations = _operations
    arm.sub_names = _subscription_meta("names")   # Microsoft.Subscription/rename
    arm.sub_tags = _subscription_meta("tags")     # Microsoft.Resources/tags/default at subscription scope
    arm.providers = _subscription_meta("providers")   # resource provider (un)registration
    # Engine state that must outlive this per-request AzureArm — durable in the Azure space:
    arm.feature_state = _subscription_meta("feature_state")                # Preview features
    arm.deployment_credentials = _subscription_meta("deployment_credentials")   # Programmatic deployment
    arm.billing_properties = _subscription_meta("billing_properties")      # Billing properties (account admin)
    arm._vm_tokens = _subscription_meta("vm_tokens")                       # Run command IMDS tokens (validated on a later request)
    try:   # APIM Key Vault named values (listValue) resolve against this space's Key Vault secrets
        from core.appliance_stores import az_kv_secrets_store
        arm.kv_secrets_store = az_kv_secrets_store()
    except Exception:
        pass
    try:   # IMDS token issue -> Entra "Managed identity sign-ins" row in this space's Graph store
        from core.appliance_stores import graph_store
        arm.graph_store = graph_store()
    except Exception:
        pass
    try:   # Azure SQL database export/import: the Azure SQL data plane (/azure-sql) + the Blob store
        from core.appliance_stores import az_blob_store, net_new_core_stores
        arm.sql_store = net_new_core_stores()["rds"]
        arm.blob_store = az_blob_store()
    except Exception:
        pass
    try:   # Event Grid event-subscription delivery to a Service Bus queue/topic destination
        from core.appliance_stores import az_servicebus_store
        arm.sb_store = az_servicebus_store()
    except Exception:
        pass
    try:                                          # Defender for Cloud's Kubernetes posture: the real Kubescape
        from providers import kubescape_runner    # CLI container, debounced in the background (never blocks)
        kubescape_runner.install()
    except Exception:
        pass
    try:                                          # shared CI seam: real BuildKit builds (+ opt-in Gitea) for Deployment Center etc.
        from providers import ci_runner
        ci_runner.install()
    except Exception:
        pass
    return arm


def _subscription_meta(key: str) -> dict:
    """Per-subscription display names / tags, persisted in the Azure space (not in the ARM
    resource map, whose values every consumer iterates as resources)."""
    from core.appliance_stores import _proxy
    return _proxy("azure_subscription_meta", lambda: {"names": {}, "tags": {}, "providers": {}, "feature_state": {},
                                                       "deployment_credentials": {}, "billing_properties": {},
                                                       "vm_tokens": {}}, key)._target()


async def _handle_core_arm(request: Request, method: str, rest: str, base: str):
    arm = core_arm()
    request.state._arm_core_recorded = True   # arm.handle() writes the security audit feed itself
    arm._base = base
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    out = arm.handle(method, "/subscriptions/" + rest, dict(request.query_params), payload)
    status, body = out.get("status", 200), out.get("body")
    resp = JSONResponse(status_code=status, content=body) if body is not None else Response(status_code=status)
    for hk, hv in (out.get("headers") or {}).items():
        resp.headers[hk] = str(hv)
    segs = [s for s in rest.split("/") if s]
    # top-level resource writes → usage + cloudsim inventory (as the catalog path does)
    if status < 300 and method in ("PUT", "PATCH", "DELETE") and "providers" in [s.lower() for s in segs]:
        i = [s.lower() for s in segs].index("providers")
        after = segs[i + 1:]
        if len(after) == 3 and after[0].lower() != "microsoft.security":   # Defender plans aren't inventory
            full_type, leaf = f"{after[0]}/{after[1]}", after[2]
            rid = "/subscriptions/" + "/".join(segs)
            _record_usage(f"azure.{'delete' if method == 'DELETE' else method.lower()}",
                          {"type": full_type, "name": leaf, "resource_id": rid})
            loc = str((body or {}).get("location") or DEFAULT_LOCATION) if isinstance(body, dict) else DEFAULT_LOCATION
            _cloudsim_sync_arm_service(full_type, rid, leaf, loc, action="delete" if method == "DELETE" else "upsert")
    return resp


async def _handle_webapp(request: Request, method: str, sub: str, rg: str | None, chain: list[str],
                         names: list[str], base: str) -> JSONResponse:
    from core import azure_webapp_core as _web
    payload = await _safe_json(request) if method in ("PUT", "PATCH", "POST") else {}
    r = _web.dispatch(_state, method, sub, rg, chain, names, payload, dict(request.query_params))
    api_version = request.query_params.get("api-version") or _web.API_VERSION
    resp = JSONResponse(status_code=r["status"], content=r["body"]) if r["body"] is not None \
        else Response(status_code=r["status"])
    if r["lro"] and r["status"] < 300:
        resp.status_code = 200 if r["status"] == 201 else r["status"]
        for hk, hv in _lro_headers(base, _make_operation(r["rid"], method), api_version).items():
            resp.headers[hk] = hv
    if r["status"] < 300 and r["verb"] in ("put", "patch", "delete") and r["rid"] and len(chain) == 2:
        _record_usage(f"azure.{r['verb']}", {"type": "Microsoft.Web/" + chain[0], "name": r["rid"].rsplit("/", 1)[-1],
                                             "resource_id": r["rid"]})
        _record_arm_activity(r["rid"], ("Microsoft.Web/" + chain[0]) + ("/delete" if r["verb"] == "delete" else "/write"), sub)   # Activity log (offline parity with Nano)
    return resp


def _provider_info(namespace: str) -> dict:
    types = []
    for c in RESOURCE_CATALOG:
        if c["namespace"].lower() == namespace.lower():
            types.append({"resourceType": c["type"], "apiVersions": [c["api_version"]],
                          "locations": [DEFAULT_LOCATION], "capabilities": "None"})
    return {"id": f"/subscriptions/{DEFAULT_SUBSCRIPTION}/providers/{namespace}",
            "namespace": namespace, "registrationState": "Registered",
            "registrationPolicy": "RegistrationRequired", "resourceTypes": types}


def _arm_action(action: str, type_chain: list[str], resource_name: str,
                parent_rid: str = "") -> JSONResponse:
    """Handle POST action verbs. Two flavors:
    1. Stateful lifecycle actions (start/powerOff/restart/deallocate on VMs):
       look up the Azure record by `parent_rid`, call into the runtime layer
       to actually start/stop the backing LXD/multipass container, and update
       `properties.runtime.containerStatus` + `properties.powerState`.
    2. Synthesized stub actions (listKeys / regenerateKey / listConnectionStrings
       / listSecrets) that return a stable response shape so clients don't 500."""
    # VM lifecycle — drive the backing container via the runtime helpers.
    if action in ("start", "poweroff", "restart", "deallocate"):
        ns = type_chain[0].lower() if type_chain else ""
        typ = type_chain[1].lower() if len(type_chain) > 1 else ""
        if ns != "microsoft.compute" or typ != "virtualmachines":
            return _error(400, "ActionNotSupported",
                f"Action '{action}' is only supported on Microsoft.Compute/virtualMachines.")
        rec = _state.get(parent_rid.lower()) if parent_rid else None
        if not rec:
            return _error(404, "ResourceNotFound",
                f"Virtual machine '{resource_name}' not found.")
        props = rec.setdefault("properties", {})
        rt = props.setdefault("runtime", {})
        container = rt.get("containerName")
        backend = rt.get("backend")
        if container and backend == "docker":
            # Docker-backed VM (Mesh / CloudLite+): drive the sibling container through the shared compute backend
            # (core.azure_arm_core), the same path the ARM core uses. Previously this fell into the metadata-only
            # branch, so powerOff/deallocate left the container running.
            from core import azure_arm_core as _core
            drove = _core._vm_drive_compute(rec, action)
            new_status = {"start": "running", "restart": "running",
                          "poweroff": "stopped", "deallocate": "deallocated"}[action]
            rt["containerStatus"] = new_status
            props["powerState"] = f"PowerState/{new_status}"
            try:
                import server as _srv
                _srv._cloudsim_sync_azure_vm_resource(rec, "upsert")
            except Exception:
                pass
            _record_usage(f"azure.vm.{action}", {"vm": resource_name, "container": container, "resource_id": parent_rid})
            return JSONResponse({"status": "Succeeded", "action": action, "container": container,
                                 "containerStatus": new_status,
                                 "note": "runtime container updated" if drove else "unchanged (backend call failed)"})
        if not container or backend not in ("lxd", "multipass"):
            # Metadata-only VM (no host runtime). Update logical state so the
            # console still reflects the action; just no real container call.
            new_status = {"start": "running", "restart": "running",
                          "poweroff": "stopped", "deallocate": "deallocated"}[action]
            rt["containerStatus"] = new_status
            props["powerState"] = f"PowerState/{new_status}"
            try:
                import server as _srv
                _srv._cloudsim_sync_azure_vm_resource(rec, "upsert")
            except Exception:
                pass
            # Activity log: record even the metadata-only transition.
            _record_usage(f"azure.vm.{action}",
                          {"vm": resource_name, "container": "(simulated)",
                           "resource_id": parent_rid})
            return JSONResponse({"status": "Succeeded", "action": action,
                                 "containerStatus": new_status,
                                 "note": "metadata-only (no runtime backing); logical state updated"})
        try:
            import server as _srv_rt
            run = _srv_rt._lxd_run_checked if backend == "lxd" else _srv_rt._multipass_run_checked
            cmd_map = {"start": "start", "poweroff": "stop", "restart": "restart", "deallocate": "stop"}
            run([cmd_map[action], container], timeout=120)
        except Exception as exc:
            return _error(500, "ActionFailed", f"{action} failed: {str(exc)[:200]}")
        new_status = {"start": "running", "restart": "running",
                      "poweroff": "stopped", "deallocate": "deallocated"}[action]
        rt["containerStatus"] = new_status
        props["powerState"] = f"PowerState/{new_status}"
        try:
            import server as _srv
            _srv._cloudsim_sync_azure_vm_resource(rec, "upsert")
        except Exception:
            pass
        # Trigger graph + summary refresh + persist.
        _record_usage(f"azure.vm.{action}",
                      {"vm": resource_name, "container": container, "resource_id": parent_rid})
        return JSONResponse({"status": "Succeeded", "action": action,
                             "container": container, "containerStatus": new_status})

    # Stateless action stubs (used by SDKs for keys, connection strings, etc.).
    if action in ("listkeys", "regeneratekey"):
        try:
            from core import azure_dataplane as _dp
            return JSONResponse(_dp.storage_keys(resource_name))
        except Exception:
            return JSONResponse({"keys": [{"keyName": "key1", "value": "c2ltdWxhdGVk", "permissions": "FULL"}]})
    if action == "listconnectionstrings":
        return JSONResponse({"connectionStrings": []})
    if action == "listsecrets":
        return JSONResponse({})
    return JSONResponse({})


class _ArmBlobHook:
    """Blob data plane (Azurite, space-scoped) for ARM operations that read/write blobs
    (API Management backup/restore) — the same store the Storage console + SDKs use."""

    def _sid(self):
        from core.azure_dataplane import _sid
        return _sid()

    def exists(self, account, container):
        from core import azure_blob_store as bs
        try:
            return container in bs.list_containers(self._sid(), account)
        except Exception:
            return False

    def put(self, account, container, name, data, content_type):
        from core import azure_blob_store as bs
        bs.put_blob(self._sid(), account, container, name, data, content_type)

    def get(self, account, container, name):
        from core import azure_blob_store as bs
        got = bs.get_blob(self._sid(), account, container, name)
        return got["data"] if got else None


def _vm_run_executor(vm: dict, script: str):
    """Run a VM run-command script in the VM's guest (its runtime container) through
    the same exec path as the in-console terminal. None when the VM has no guest
    runtime (metadata-only VM) — the run is then recorded as not executed."""
    rt = ((vm.get("properties") or {}).get("runtime") or {})
    if not isinstance(rt, dict) or not rt.get("containerName"):
        return None
    if rt.get("backend") == "docker":
        # Docker-backed VM: exec in the sibling container through the shared compute backend.
        from core import azure_arm_core as _core
        return _core._vm_guest_exec(vm, script)
    try:
        import server as _srv
        inst = _srv._azure_vm_flat_instance(vm)
        _srv._azure_vm_sync(inst, vm)
        if str(inst.get("state") or "").lower() != "running":
            return None
        res = _srv._console_execute(inst, script)
        return (int(res.get("exit_code", 1)), str(res.get("stdout", res.get("output", ""))), str(res.get("stderr", "")))
    except Exception:
        return None


async def _safe_json(request: Request) -> dict:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


def _list(sub: str, rg: str | None, full_type: str, parent: str | None = None) -> JSONResponse:
    ft = full_type.lower()
    pfx = parent.lower() + "/" if parent else None
    items = []
    for rec in list(_state.values()):
        if rec.get("_type", "").lower() != ft:
            continue
        if pfx and not str(rec.get("id", "")).lower().startswith(pfx):
            continue
        if rec.get("_sub") != sub:
            continue
        if rg is not None and (rec.get("_rg") or "").lower() != rg.lower():
            continue
        from core import azure_arm_ext_core as _ext
        _ext.after_upsert(_state, rec)
        items.append(_view(rec))
    return JSONResponse({"value": items})


# Azure ARM resource type → tier quantity-cap bucket. Used by the create-side
# gate to enforce Free=1 VM, 1 DB, 1 storage account, 1 APIM, 1 Function App
# per space. Tiers higher than Free relax these.
_AZURE_TYPE_TO_QUANTITY_KEY = {
    "microsoft.compute/virtualmachines":       "vm",
    "microsoft.sql/servers/databases":         "database",
    "microsoft.storage/storageaccounts":       "bucket",
    "microsoft.servicebus/namespaces/queues":  "queue",
    "microsoft.apimanagement/service":         "api_gateway",
    "microsoft.web/sites":                     "lambda_function",
    "microsoft.keyvault/vaults":               "kms_key",
}


def _enforce_azure_quantity_cap(_srv_mod_unused, full_type: str, method: str) -> None:
    """Call into enforce_quantity_cap for Azure ARM create/PATCH ops."""
    if method not in ("PUT", "PATCH"):
        return
    rt = _AZURE_TYPE_TO_QUANTITY_KEY.get(full_type.lower())
    if rt:
        from core.app_context import enforce_quantity_cap
        enforce_quantity_cap(rt)


def _upsert(rid: str, key: str, full_type: str, name: str, catalog: dict,
            payload: dict, base: str, patch: bool = False) -> JSONResponse:
    """Generic catalog-resource create / update — the shared core ARM engine's
    (AzureArm._upsert: defaults, payload overlay incl. identity, simulator-origin endpoints,
    systemData) over this offline `_state`, so a record is shaped exactly as on Nano."""
    out = core_arm()._upsert(rid, key, full_type, name, catalog, payload or {}, base, patch=patch)
    return JSONResponse(status_code=out["status"], content=out["body"])


def _rg_from_id(rid: str) -> str | None:
    parts = rid.split("/")
    for i, p in enumerate(parts):
        if p.lower() == "resourcegroups" and i + 1 < len(parts):
            return parts[i + 1]
    return None


# --- console support -------------------------------------------------------
def catalog_for_console() -> list[dict]:
    """Catalog trimmed to what the console needs (no python defaults objects
    the browser doesn't use beyond rendering). Includes the multi-step Create
    wizard schema (Phase B) when one is defined for the service; the SPA
    renders it as a portal-style tabbed wizard, falling back to the flat
    ``createFields`` form when ``wizard`` is absent."""
    from core.azure_wizards import WIZARDS
    from core.azure_subblades import SUB_BLADES
    out = []
    for c in RESOURCE_CATALOG:
        if c.get("hidden"):          # ARM-addressable helper types (e.g. Container Apps environments)
            continue
        entry = {
            "key": c["key"], "label": c["label"], "icon": c["icon"],
            "namespace": c["namespace"], "type": c["type"],
            "apiVersion": c["api_version"], "scope": c["scope"],
            "columns": c["columns"], "createFields": c["create_fields"],
            "children": c.get("children", []),
        }
        if c.get("banner"):
            entry["banner"] = c["banner"]
        if c["key"] in WIZARDS:
            entry["wizard"] = WIZARDS[c["key"]]
        if c["key"] in SUB_BLADES:
            # Phase C — left sub-nav for the resource detail blade. The SPA
            # renders this as the portal-style two-pane layout (sub-nav left,
            # content swap right).
            entry["subBlades"] = SUB_BLADES[c["key"]]
        out.append(entry)
    return out


_BUILTIN_ROLES = [
    {"id": "owner", "name": "Owner", "properties": {"roleName": "Owner", "type": "BuiltInRole", "description": "Full access to all resources", "permissions": [{"actions": ["*"], "notActions": []}]}},
    {"id": "contributor", "name": "Contributor", "properties": {"roleName": "Contributor", "type": "BuiltInRole", "description": "Create and manage all resources, but cannot grant access", "permissions": [{"actions": ["*"], "notActions": ["Microsoft.Authorization/*/Write", "Microsoft.Authorization/*/Delete"]}]}},
    {"id": "reader", "name": "Reader", "properties": {"roleName": "Reader", "type": "BuiltInRole", "description": "View all resources", "permissions": [{"actions": ["*/read"], "notActions": []}]}},
    {"id": "vm-contributor", "name": "Virtual Machine Contributor", "properties": {"roleName": "Virtual Machine Contributor", "type": "BuiltInRole", "description": "Manage VMs but not access", "permissions": [{"actions": ["Microsoft.Compute/*"], "notActions": []}]}},
    {"id": "storage-contributor", "name": "Storage Account Contributor", "properties": {"roleName": "Storage Account Contributor", "type": "BuiltInRole", "description": "Manage storage accounts", "permissions": [{"actions": ["Microsoft.Storage/*"], "notActions": []}]}},
    {"id": "sql-contributor", "name": "SQL DB Contributor", "properties": {"roleName": "SQL DB Contributor", "type": "BuiltInRole", "description": "Manage SQL databases", "permissions": [{"actions": ["Microsoft.Sql/*"], "notActions": []}]}},
]


def seed() -> None:
    """Populate one example resource per top-level service so grids aren't
    empty on first load. Idempotent."""
    if _state:
        return
    sub, rg, base = DEFAULT_SUBSCRIPTION, DEFAULT_RG, "http://localhost:9000"
    samples = {
        "vm": "vm-web-01", "storage": "stcloudlearndemo", "sql": "sql-cloudlearn",
        "servicebus": "sb-cloudlearn", "cosmos": "cosmos-cloudlearn",
        "functionapp": "fn-orders", "apim": "apim-cloudlearn",
        "vnet": "vnet-cloudlearn", "rbac": "11111111-1111-1111-1111-111111111111",
        "role_definition": "owner",
    }
    for c in RESOURCE_CATALOG:
        name = samples.get(c["key"])
        if name is None:
            continue
        full_type = c["namespace"] + "/" + c["type"]
        rid = f"/subscriptions/{sub}/resourceGroups/{rg}/providers/{full_type}/{name}"
        _upsert(rid, rid.lower(), full_type, name, c, {}, base)
    # a couple of nested children for richer grids
    sql_db = f"/subscriptions/{sub}/resourceGroups/{rg}/providers/Microsoft.Sql/servers/sql-cloudlearn/databases/appdb"
    _upsert(sql_db, sql_db.lower(), "Microsoft.Sql/servers/databases", "appdb",
            _BY_TYPE[("microsoft.sql", "servers")], {"properties": {"status": "Online"}}, base)
    sb_q = f"/subscriptions/{sub}/resourceGroups/{rg}/providers/Microsoft.ServiceBus/namespaces/sb-cloudlearn/queues/orders"
    _upsert(sb_q, sb_q.lower(), "Microsoft.ServiceBus/namespaces/queues", "orders",
            _BY_TYPE[("microsoft.servicebus", "namespaces")], {"properties": {"status": "Active"}}, base)
    # Seed built-in role definitions
    role_def_catalog = _BY_TYPE.get(("microsoft.authorization", "roledefinitions"))
    if role_def_catalog:
        for role in _BUILTIN_ROLES:
            full_type = "Microsoft.Authorization/roleDefinitions"
            rid = f"/subscriptions/{sub}/providers/{full_type}/{role['id']}"
            _upsert(rid, rid.lower(), full_type, role["name"], role_def_catalog,
                    {"properties": role["properties"]}, base)


def _provision_on_create(full_type: str, rec: dict | None, base: str) -> None:
    """Data-plane provisioning hook (real Postgres DB for SQL, etc.). Never
    breaks the control plane — failures are swallowed."""
    if not rec:
        return
    try:
        from core import azure_dataplane as _dp
        _dp.on_create(full_type, rec, base)
    except Exception:
        pass


def _cascade_rg_delete_runtime(rg: str) -> None:
    """Resource-group DELETE removes every child from ARM state; also tear down the
    runtime / data-plane state each child owns (VM containers, Key Vault secrets,
    managed SQL engines) exactly as a per-resource DELETE does. Best-effort."""
    try:
        kids = [r for r in list(_state.values())
                if isinstance(r, dict) and (r.get("_rg") or "").lower() == rg.lower()
                and r.get("type") != "Microsoft.Resources/resourceGroups"]
    except Exception:
        return
    for rec in kids:
        try:
            _deprovision_on_delete(str(rec.get("type") or ""), rec)
        except Exception:
            pass


def _deprovision_on_delete(full_type: str, rec: dict | None) -> None:
    if not rec:
        return
    if "microsoft.servicebus/" in str(full_type or rec.get("type") or "").lower():
        try:   # an ARM-deleted queue/topic/subscription/rule leaves the shared store the REST wire + AMQP serve
            from core import azure_servicebus_core as _sbc
            from core.appliance_stores import az_servicebus_store
            _sbc.arm_drop(az_servicebus_store(), dict(rec, _type=rec.get("_type") or full_type))
        except Exception:
            pass
    try:
        from core import azure_dataplane as _dp
        _dp.on_delete(full_type, rec)
    except Exception:
        pass


def operation_status(op_id: str) -> dict | None:
    return _operations.get(op_id)


def build_openapi() -> dict:
    """Synthesize an OpenAPI 3 spec for the Azure ARM surface from the catalog
    (the live endpoints are served by the generic catch-all, which isn't in the
    FastAPI schema — so we describe them here for the Azure Swagger console)."""
    sub_p = {"name": "subscriptionId", "in": "path", "required": True,
             "schema": {"type": "string", "default": DEFAULT_SUBSCRIPTION}}
    rg_p = {"name": "resourceGroupName", "in": "path", "required": True,
            "schema": {"type": "string", "default": DEFAULT_RG}}

    def apiver(default: str):
        return {"name": "api-version", "in": "query", "required": True,
                "schema": {"type": "string", "default": default}}

    def name_p(label: str):
        return {"name": "resourceName", "in": "path", "required": True,
                "schema": {"type": "string"}, "description": label}

    paths: dict[str, dict] = {}
    paths["/subscriptions/{subscriptionId}/resourcegroups"] = {
        "get": {"tags": ["Resource Groups"], "summary": "List resource groups",
                "parameters": [sub_p, apiver("2021-04-01")],
                "responses": {"200": {"description": "OK"}}}}

    for c in RESOURCE_CATALOG:
        ns, typ, ver, label = c["namespace"], c["type"], c["api_version"], c["label"]
        coll = f"/subscriptions/{{subscriptionId}}/resourceGroups/{{resourceGroupName}}/providers/{ns}/{typ}"
        item = coll + "/{resourceName}"
        body_example = {"location": DEFAULT_LOCATION, **{k: v for k, v in c.get("defaults", {}).items()}}
        paths[coll] = {
            "get": {"tags": [label], "summary": f"List {label}",
                    "parameters": [sub_p, rg_p, apiver(ver)],
                    "responses": {"200": {"description": "OK"}}}}
        paths[item] = {
            "get": {"tags": [label], "summary": f"Get {label[:-1] if label.endswith('s') else label}",
                    "parameters": [sub_p, rg_p, name_p(c["label"]), apiver(ver)],
                    "responses": {"200": {"description": "OK"}, "404": {"description": "Not found"}}},
            "put": {"tags": [label], "summary": f"Create or update {label[:-1] if label.endswith('s') else label}",
                    "parameters": [sub_p, rg_p, name_p(c["label"]), apiver(ver)],
                    "requestBody": {"required": True, "content": {"application/json": {
                        "schema": {"type": "object"}, "example": body_example}}},
                    "responses": {"200": {"description": "Updated"}, "201": {"description": "Created"}}},
            "delete": {"tags": [label], "summary": f"Delete {label[:-1] if label.endswith('s') else label}",
                       "parameters": [sub_p, rg_p, name_p(c["label"]), apiver(ver)],
                       "responses": {"200": {"description": "Deleted"}, "204": {"description": "No content"}}}}
        for child in c.get("children", []):
            ccoll = item + f"/{child['type']}"
            citem = ccoll + "/{childName}"
            cn = {"name": "childName", "in": "path", "required": True, "schema": {"type": "string"}}
            paths[ccoll] = {"get": {"tags": [label], "summary": f"List {child['label']} ({label})",
                                    "parameters": [sub_p, rg_p, name_p(c["label"]), apiver(ver)],
                                    "responses": {"200": {"description": "OK"}}}}
            paths[citem] = {
                "put": {"tags": [label], "summary": f"Create/update {child['label'][:-1] if child['label'].endswith('s') else child['label']}",
                        "parameters": [sub_p, rg_p, name_p(c["label"]), cn, apiver(ver)],
                        "requestBody": {"content": {"application/json": {"schema": {"type": "object"}, "example": {"properties": {}}}}},
                        "responses": {"200": {"description": "OK"}, "201": {"description": "Created"}}},
                "delete": {"tags": [label], "summary": f"Delete {child['label'][:-1] if child['label'].endswith('s') else child['label']}",
                           "parameters": [sub_p, rg_p, name_p(c["label"]), cn, apiver(ver)],
                           "responses": {"200": {"description": "Deleted"}}}}

    return {
        "openapi": "3.0.2",
        "info": {"title": "CloudLearn — Azure API",
                 "version": "2.0.0",
                 "description": "Azure Resource Manager (ARM) control plane — 9 simulated services. "
                                "Set `api-version` (pre-filled). All endpoints accept fake credentials."},
        "paths": paths,
    }


def register(app, _h=None) -> None:
    """Register the generic ARM catch-all + console catalog endpoint.

    No global seed: Azure resources are space-scoped + persisted (server injects
    a _SpaceScopedDictProxy as `_state`), so each space starts empty and fills
    as the user/SDK creates resources — exactly like AWS/GCP."""

    @app.get("/api/azure/catalog", include_in_schema=False)
    def azure_catalog():
        return {"subscription": DEFAULT_SUBSCRIPTION, "resourceGroup": DEFAULT_RG,
                "location": DEFAULT_LOCATION, "services": catalog_for_console()}

    @app.get("/api/azure/operations/{op_id}", include_in_schema=False)
    def azure_operation(op_id: str):
        op = operation_status(op_id)
        if not op:
            # Unknown ops are treated as already-completed (idempotent poll).
            return {"status": "Succeeded"}
        doc = {"id": op["id"], "name": op["name"], "status": op["status"],
               "startTime": op["startTime"], "endTime": op["endTime"],
               "properties": {"provisioningState": op["status"]}}
        return {**doc, **op["result"]} if op.get("result") else doc

    # v2.4.0: when the unified wire ingress is on, RETIRE the bespoke Azure native
    # wire — the data plane (azure_dataplane: Blob/Queue/Cosmos) AND the ARM control
    # plane (/subscriptions/*) fall through to core.wire_ingress. The /api/azure/*
    # console routes above stay registered. Default OFF → unchanged.
    import os as _os
    _UNIFIED = _os.environ.get("VYOMI_UNIFIED_INGRESS", "").strip().lower() in ("1", "true", "yes")

    # Data-plane sub-apps (Blob REST, SQL connect, Service Bus, Cosmos).
    if not _UNIFIED:
        try:
            from core import azure_dataplane as _dp
            _dp.register(app)
        except Exception:
            pass

    async def arm_dispatch(rest: str, request: Request):
        return await handle_arm(request, rest)

    # `az login` discovers the account here: the space's one subscription and its tenant.
    async def arm_subscriptions():
        return JSONResponse({"value": [_arm.subscription_doc()]})

    async def arm_tenants():
        return JSONResponse(_arm.tenants_doc())

    if not _UNIFIED:
        app.add_api_route("/subscriptions", arm_subscriptions, methods=["GET"], include_in_schema=False)
        app.add_api_route("/tenants", arm_tenants, methods=["GET"], include_in_schema=False)
        app.add_api_route("/subscriptions/{rest:path}", arm_dispatch,
                          methods=["GET", "PUT", "POST", "PATCH", "DELETE"],
                          include_in_schema=False)

    # Azure Resource Graph is TENANT-scoped: POST /providers/Microsoft.ResourceGraph/resources (no /subscriptions prefix), what
    # `az graph query` and the Resource Graph Explorer call. The shared ARM core answers it; without this route the request fell
    # through to the S3 catch-all (405 MethodNotAllowed).
    async def arm_resourcegraph(request: Request):
        from core import app_context as _ctx
        payload = await _safe_json(request) if request.method == "POST" else {}
        _tok = _ctx.REQUEST_PROVIDER.set("azure")   # a tenant-scoped path carries no /subscriptions prefix, so nothing else selects the Azure space
        try:
            out = core_arm().handle(request.method, "/providers/Microsoft.ResourceGraph/resources", dict(request.query_params), payload)
        finally:
            _ctx.REQUEST_PROVIDER.reset(_tok)
        body = out.get("body")
        resp = JSONResponse(status_code=out.get("status", 200), content=body) if body is not None else Response(status_code=out.get("status", 200))
        for hk, hv in (out.get("headers") or {}).items():
            resp.headers[hk] = str(hv)
        return resp

    app.add_api_route("/providers/Microsoft.ResourceGraph/resources", arm_resourcegraph, methods=["GET", "POST"], include_in_schema=False)
