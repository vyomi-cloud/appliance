# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Vyomi subset of Azure's built-in policy definitions and initiatives (substrate-free data).

LABEL: this is a small hand-written subset, NOT the Microsoft catalog. Every definition carries
``metadata.vyomiSubset = true``; rules are Vyomi approximations over the properties Vyomi stores. GUIDs marked
``vyomiIdSource: "microsoft-recalled"`` were written from memory of the public catalog and have NOT been checked against it;
``"vyomi"`` ones are Vyomi-generated ids (uuid5) for policies that have no (known) Microsoft equivalent.
"""
from __future__ import annotations

import uuid

_NS = uuid.UUID("6f1d5a52-4f0e-4c61-9f6f-76796f6d6964")
EFFECTS = ["Audit", "Deny", "Disabled"]
_DEF = "/providers/Microsoft.Authorization/policyDefinitions/"
_SET = "/providers/Microsoft.Authorization/policySetDefinitions/"


def _eff_param(default, allowed=None):
    return {"effect": {"type": "String", "defaultValue": default, "allowedValues": allowed or EFFECTS,
                       "metadata": {"displayName": "Effect"}}}


def _d(guid, name, category, desc, rule, params=None, mode="Indexed", source="microsoft-recalled", version="1.0.0"):
    g = guid or str(uuid.uuid5(_NS, "builtin/" + name))
    return {"id": _DEF + g, "name": g, "type": "Microsoft.Authorization/policyDefinitions",
            "properties": {"policyType": "BuiltIn", "mode": mode, "displayName": name,
                           "description": desc + " (Vyomi subset: approximated over the properties Vyomi stores.)",
                           "metadata": {"category": category, "version": version, "vyomiSubset": True, "vyomiIdSource": source if guid else "vyomi"},
                           "parameters": params or {}, "policyRule": rule}}


def _audit(cond, params=None, eff_default="Audit"):
    return {"if": cond, "then": {"effect": "[parameters('effect')]"}}, {**_eff_param(eff_default), **(params or {})}


def _t(rtype):
    return {"field": "type", "equals": rtype}


def _simple(guid, name, cat, desc, rtype, cond, params=None, eff_default="Audit", mode="Indexed", source="microsoft-recalled"):
    rule, p = _audit({"allOf": [_t(rtype), cond]} if rtype else cond, params, eff_default)
    return _d(guid, name, cat, desc, rule, p, mode, source)


def _ainex(guid, name, cat, desc, if_cond, details, eff="AuditIfNotExists", mode="Indexed", params=None, source="microsoft-recalled"):
    rule = {"if": if_cond, "then": {"effect": "[parameters('effect')]", "details": details}}
    return _d(guid, name, cat, desc, rule, {**_eff_param(eff, [eff, "Disabled"]), **(params or {})}, mode, source)


def _defender(guid, plan, label):
    return _ainex(guid, f"Azure Defender for {label} should be enabled", "Security Center",
                  f"Microsoft Defender for {label} provides threat protection for that resource type.",
                  {"field": "type", "equals": "Microsoft.Resources/subscriptions"},
                  {"type": "Microsoft.Security/pricings", "name": plan, "existenceScope": "Subscription",
                   "existenceCondition": {"field": "Microsoft.Security/pricings/pricingTier", "equals": "Standard"}}, mode="All")


def _tag_param(name="tagName"):
    return {name: {"type": "String", "metadata": {"displayName": "Tag Name", "description": "Name of the tag, such as 'environment'"}}}


_TAGV = {"tagValue": {"type": "String", "metadata": {"displayName": "Tag Value"}}}


def _defs() -> list:
    L = []
    a = L.append
    st, kv = "Microsoft.Storage/storageAccounts", "Microsoft.KeyVault/vaults"
    a(_simple("34c877ad-507e-4c82-993e-3452a6e0ad3c", "Storage accounts should restrict network access", "Storage",
              "Network access to storage accounts should be restricted using network rules.", st,
              {"field": "Microsoft.Storage/storageAccounts/networkAcls.defaultAction", "equals": "Allow"}))
    a(_simple("4fa4b6c0-31ca-4c0d-b10d-24b96f62a751", "Storage account public access should be disallowed", "Storage",
              "Anonymous public read access to containers and blobs is a convenient way to share data but might present security risks.", st,
              {"field": "Microsoft.Storage/storageAccounts/allowBlobPublicAccess", "notEquals": False}))
    a(_simple("fe83a0eb-a853-422d-aac2-1bffd182c5d0", "Storage accounts should have the specified minimum TLS version", "Storage",
              "Configure a minimum TLS version for secure communication.", st,
              {"field": "Microsoft.Storage/storageAccounts/minimumTlsVersion", "notEquals": "[parameters('minimumTlsVersion')]"},
              {"minimumTlsVersion": {"type": "String", "defaultValue": "TLS1_2", "allowedValues": ["TLS1_0", "TLS1_1", "TLS1_2"]}}))
    a(_simple("b2982f36-99f2-4db5-8eff-283140c09693", "Storage accounts should disable public network access", "Storage",
              "Disabling public network access improves security by ensuring the storage account is not exposed on the public internet.", st,
              {"field": "Microsoft.Storage/storageAccounts/publicNetworkAccess", "notEquals": "Disabled"}))
    a(_simple("6fac406b-40ca-413b-bf8e-0bf964659c25", "Storage accounts should use customer-managed key for encryption", "Storage",
              "Secure your blob and file storage account with greater flexibility using customer-managed keys.", st,
              {"field": "Microsoft.Storage/storageAccounts/encryption.keySource", "notEquals": "Microsoft.Keyvault"}, eff_default="Audit"))
    a(_simple("8c6a50c6-9ffd-4ae7-986f-5fa6111f9a54", "Storage accounts should prevent shared key access", "Storage",
              "Audit requirement of Azure Active Directory (Azure AD) to authorize requests for the account.", st,
              {"field": "Microsoft.Storage/storageAccounts/allowSharedKeyAccess", "notEquals": False}))
    a(_simple("7433c107-6db4-4ad1-b57a-a76dce0154a1", "Allowed storage account SKUs", "Storage",
              "Restricts the set of storage account SKUs your organization can deploy.", st,
              {"not": {"field": "Microsoft.Storage/storageAccounts/sku.name", "in": "[parameters('listOfAllowedSKUs')]"}},
              {"listOfAllowedSKUs": {"type": "Array", "defaultValue": ["Standard_LRS", "Standard_GRS"], "metadata": {"displayName": "Allowed SKUs"}}},
              eff_default="Deny"))
    a(_simple("1e66c121-a66a-4b1f-9b83-0fd99bf0fc2d", "Key vaults should have soft delete enabled", "Key Vault",
              "Deleting a key vault without soft delete enabled permanently deletes all secrets, keys, and certificates stored in it.", kv,
              {"anyOf": [{"field": "Microsoft.KeyVault/vaults/enableSoftDelete", "exists": "false"},
                         {"field": "Microsoft.KeyVault/vaults/enableSoftDelete", "equals": False}]}, eff_default="Audit"))
    a(_simple("0b60c0b2-2dc2-4e1c-b5c9-abbed971de53", "Key vaults should have deletion protection enabled", "Key Vault",
              "Malicious deletion of a key vault can lead to permanent data loss. Purge protection protects against insider attacks.", kv,
              {"field": "Microsoft.KeyVault/vaults/enablePurgeProtection", "notEquals": True}))
    a(_simple("55615ac9-af46-4a59-874e-391cc3dfb490", "Azure Key Vault should have firewall enabled", "Key Vault",
              "Enable the key vault firewall so that the key vault is not accessible by default to any public IPs.", kv,
              {"field": "Microsoft.KeyVault/vaults/networkAcls.defaultAction", "notEquals": "Deny"}))
    a(_simple("405c5871-3e91-4644-8a63-58e19d68ff5b", "Azure Key Vault should disable public network access", "Key Vault",
              "Disable public network access for your key vault so that it is not accessible over the public internet.", kv,
              {"field": "Microsoft.KeyVault/vaults/publicNetworkAccess", "notEquals": "Disabled"}))
    a(_simple("a6abeaec-4d90-4a02-805f-6b26c4d3fbe9", "Azure Key Vaults should use private link", "Key Vault",
              "Private link lets you connect your key vault to your Azure resources without sending traffic over the public internet.", kv,
              {"count": {"field": "Microsoft.KeyVault/vaults/privateEndpointConnections[*]"}, "equals": 0}))
    a(_simple("404c3081-a854-4457-ae30-26a93ef643f9", "Secure transfer to storage accounts should be enabled", "Storage",
              "Audit requirement of Secure transfer in your storage account.", st,
              {"field": "Microsoft.Storage/storageAccounts/supportsHttpsTrafficOnly", "equals": False}))
    # Defender for Cloud plans (audit-if-not-exists on the subscription)
    for guid, plan, label in [("4da35fc9-c9e7-4960-aec9-797fe7d9051d", "VirtualMachines", "servers"),
                              ("2913021d-f2fd-4f3d-b958-22354e2bdbcb", "AppServices", "App Service"),
                              ("7fe3b40f-802b-4cdd-8bd4-fd799c948cc2", "SqlServers", "Azure SQL Database servers"),
                              ("0e6763cc-5078-4e64-889d-ff4d9a839047", "KeyVaults", "Key Vault"),
                              ("308fbb08-4ab8-4e67-9b29-592e93fb94fa", "StorageAccounts", "Storage"),
                              ("c3d20c29-b36d-48fe-808b-99a87530ad99", "Arm", "Resource Manager"),
                              ("bdc59948-5574-49b3-bb91-76b7c986428d", "Dns", "DNS"),
                              ("0a9fbe0d-c5c4-4da8-87d8-f4fd77338835", "OpenSourceRelationalDatabases", "open-source relational databases")]:
        a(_defender(guid, plan, label))
    a(_ainex(None, "Configure Microsoft Defender for Servers to be enabled (Vyomi)", "Security Center",
             "Deploys the Defender for Servers pricing plan on the subscription.",
             {"field": "type", "equals": "Microsoft.Resources/subscriptions"},
             {"type": "Microsoft.Security/pricings", "name": "VirtualMachines", "existenceScope": "Subscription",
              "existenceCondition": {"field": "Microsoft.Security/pricings/pricingTier", "equals": "Standard"},
              "roleDefinitionIds": ["/providers/Microsoft.Authorization/roleDefinitions/8e3af657-a8ff-443c-a75c-2fe8c4bcb635"],
              "deployment": {"location": "eastus", "properties": {"mode": "incremental", "template": {"resources": [
                  {"type": "Microsoft.Security/pricings", "apiVersion": "2024-01-01", "name": "VirtualMachines",
                   "properties": {"pricingTier": "Standard", "subPlan": "P1"}}]}}}},
             eff="DeployIfNotExists", mode="All"))
    a(_ainex(None, "Configure Microsoft Defender for Key Vault to be enabled (Vyomi)", "Security Center",
             "Deploys the Defender for Key Vault pricing plan on the subscription.",
             {"field": "type", "equals": "Microsoft.Resources/subscriptions"},
             {"type": "Microsoft.Security/pricings", "name": "KeyVaults", "existenceScope": "Subscription",
              "existenceCondition": {"field": "Microsoft.Security/pricings/pricingTier", "equals": "Standard"},
              "roleDefinitionIds": ["/providers/Microsoft.Authorization/roleDefinitions/8e3af657-a8ff-443c-a75c-2fe8c4bcb635"],
              "deployment": {"location": "eastus", "properties": {"mode": "incremental", "template": {"resources": [
                  {"type": "Microsoft.Security/pricings", "apiVersion": "2024-01-01", "name": "KeyVaults",
                   "properties": {"pricingTier": "Standard"}}]}}}},
             eff="DeployIfNotExists", mode="All"))
    # compute / network / data
    vm = "Microsoft.Compute/virtualMachines"
    a(_simple("cccc23c7-8427-4f53-ad12-b6a63eb452b3", "Allowed virtual machine size SKUs", "Compute",
              "Restricts the set of virtual machine size SKUs your organization can deploy.", vm,
              {"not": {"field": "Microsoft.Compute/virtualMachines/hardwareProfile.vmSize", "in": "[parameters('listOfAllowedSKUs')]"}},
              {"listOfAllowedSKUs": {"type": "Array", "defaultValue": ["Standard_B1s", "Standard_B2s", "Standard_D2s_v3"], "metadata": {"displayName": "Allowed SKUs"}}},
              eff_default="Deny"))
    a(_simple("06a78e20-9358-41c9-923c-fb736d382a4d", "Audit VMs that do not use managed disks", "Compute",
              "Audits virtual machines whose OS disk is not a managed disk.", vm,
              {"field": "Microsoft.Compute/virtualMachines/storageProfile.osDisk.managedDisk.id", "exists": "false"}))
    a(_simple("fc4d8e41-e223-45ea-9bf5-eada37891d87", "Virtual machines and virtual machine scale sets should have encryption at host enabled", "Compute",
              "Use encryption at host to get end-to-end encryption for your virtual machine data.", vm,
              {"field": "Microsoft.Compute/virtualMachines/securityProfile.encryptionAtHost", "notEquals": True}))
    a(_simple("83a86a26-fd1f-447c-b59d-e51f44264114", "Network interfaces should not have public IPs", "Network",
              "Network interfaces configured with a public IP allow inbound/outbound internet communication.", "Microsoft.Network/networkInterfaces",
              {"count": {"field": "Microsoft.Network/networkInterfaces/ipconfigurations[*]", "where": {"field": "Microsoft.Network/networkInterfaces/ipconfigurations[*].publicIpAddress.id", "exists": "true"}}, "greater": 0},
              eff_default="Deny"))
    a(_simple(None, "Network security groups should not allow management ports from the internet (Vyomi)", "Network",
              "Audits inline NSG rules that allow SSH (22) or RDP (3389) from any / Internet source.", "Microsoft.Network/networkSecurityGroups",
              {"count": {"field": "Microsoft.Network/networkSecurityGroups/securityRules[*]", "where": {"allOf": [
                  {"field": "Microsoft.Network/networkSecurityGroups/securityRules[*].direction", "equals": "Inbound"},
                  {"field": "Microsoft.Network/networkSecurityGroups/securityRules[*].access", "equals": "Allow"},
                  {"field": "Microsoft.Network/networkSecurityGroups/securityRules[*].sourceAddressPrefix", "in": ["*", "Internet", "0.0.0.0/0"]},
                  {"anyOf": [{"field": "Microsoft.Network/networkSecurityGroups/securityRules[*].destinationPortRange", "in": ["22", "3389", "*"]}]}]}},
               "greater": 0}))
    a(_simple("e71308d3-144b-4262-b144-efdc3cc90517", "Subnets should be associated with a Network Security Group", "Network",
              "Protect your subnet from potential threats by restricting access to it with a Network Security Group.", "Microsoft.Network/virtualNetworks",
              {"count": {"field": "Microsoft.Network/virtualNetworks/subnets[*]", "where": {"allOf": [
                  {"field": "Microsoft.Network/virtualNetworks/subnets[*].name", "notIn": ["GatewaySubnet", "AzureFirewallSubnet", "AzureBastionSubnet"]},
                  {"field": "Microsoft.Network/virtualNetworks/subnets[*].networkSecurityGroup.id", "exists": "false"}]}}, "greater": 0}))
    web = "Microsoft.Web/sites"
    a(_simple("a4af4a39-4135-47fb-b175-47fbdf85311d", "App Service apps should only be accessible over HTTPS", "App Service",
              "Use of HTTPS ensures server/service authentication and protects data in transit.", web,
              {"allOf": [{"field": "kind", "notLike": "functionapp*"}, {"field": "Microsoft.Web/sites/httpsOnly", "notEquals": True}]}))
    a(_simple("6d555dd1-86f2-4f1c-8ed7-5abae7c6cbab", "Function apps should only be accessible over HTTPS", "App Service",
              "Use of HTTPS ensures server/service authentication and protects data in transit.", web,
              {"allOf": [{"field": "kind", "like": "functionapp*"}, {"field": "Microsoft.Web/sites/httpsOnly", "notEquals": True}]}))
    a(_simple("1b8ca024-1d5c-4dec-8995-b1a932b41780", "Public network access on Azure SQL Database should be disabled", "SQL",
              "Disabling the public network access property improves security by ensuring your Azure SQL Database can only be accessed from a private endpoint.",
              "Microsoft.Sql/servers", {"field": "Microsoft.Sql/servers/publicNetworkAccess", "notEquals": "Disabled"}))
    a(_simple("17k78e20-9358-41c9-923c-fb736d382a12", "Transparent Data Encryption on SQL databases should be enabled", "SQL",
              "Transparent data encryption should be enabled to protect data-at-rest and meet compliance requirements.",
              "Microsoft.Sql/servers/databases", {"field": "Microsoft.Sql/servers/databases/transparentDataEncryption.state", "equals": "Disabled"}))
    a(_ainex("a6fb4358-5bf4-4ad7-ba82-2cd2f41ce5e9", "Auditing on SQL server should be enabled", "SQL",
             "Auditing on your SQL Server should be enabled to track database activities across all databases on the server.",
             {"field": "type", "equals": "Microsoft.Sql/servers"},
             {"type": "Microsoft.Sql/servers/auditingSettings", "name": "default",
              "existenceCondition": {"field": "Microsoft.Sql/servers/auditingSettings/state", "equals": "Enabled"}}))
    a(_simple("d0793b48-0edc-4296-a390-4c75d1bdfd71", "Container registries should not allow unrestricted network access", "Container Registry",
              "Azure container registries by default accept connections over the internet from hosts on any network.",
              "Microsoft.ContainerRegistry/registries",
              {"allOf": [{"field": "Microsoft.ContainerRegistry/registries/publicNetworkAccess", "notEquals": "Disabled"},
                         {"field": "Microsoft.ContainerRegistry/registries/networkRuleSet.defaultAction", "notEquals": "Deny"}]}))
    cosmos = "Microsoft.DocumentDB/databaseAccounts"
    a(_simple("797b37f7-06b8-444c-b1ad-fc62867f335a", "Azure Cosmos DB should disable public network access", "Cosmos DB",
              "Disabling public network access improves security by ensuring that your CosmosDB account isn't exposed on the public internet.", cosmos,
              {"field": "Microsoft.DocumentDB/databaseAccounts/publicNetworkAccess", "notEquals": "Disabled"}))
    a(_simple("862e97cf-49fc-4a5c-9de4-809c9a6ac69e", "Azure Cosmos DB accounts should have firewall rules", "Cosmos DB",
              "Firewall rules should be defined on your Azure Cosmos DB accounts to prevent traffic from unauthorized sources.", cosmos,
              {"allOf": [{"field": "Microsoft.DocumentDB/databaseAccounts/isVirtualNetworkFilterEnabled", "notEquals": True},
                         {"count": {"field": "Microsoft.DocumentDB/databaseAccounts/ipRules[*]"}, "equals": 0}]}))
    aks = "Microsoft.ContainerService/managedClusters"
    a(_simple("0a15ec92-a229-4763-bb14-0ea34a568f8d", "Azure Policy Add-on for Kubernetes service (AKS) should be installed and enabled on your clusters", "Kubernetes",
              "Azure Policy Add-on for Kubernetes service (AKS) extends Gatekeeper v3.", aks,
              {"field": "Microsoft.ContainerService/managedClusters/addonProfiles.azurepolicy.enabled", "notEquals": True}))
    a(_simple("040732e8-d947-40b8-95d6-854c95024bf8", "Azure Kubernetes Service Private Clusters should be enabled", "Kubernetes",
              "Enable the private cluster feature for your AKS cluster to ensure network traffic between your API server and your node pools remains on the private network only.", aks,
              {"field": "Microsoft.ContainerService/managedClusters/apiServerAccessProfile.enablePrivateCluster", "notEquals": True}))
    # governance / tags / locations
    a(_d("e765b5de-1225-4ba3-bd56-1ac6695af988", "Allowed locations for resource groups", "General",
         "Restricts the locations resource groups can be created in.",
         {"if": {"allOf": [{"field": "type", "equals": "Microsoft.Resources/subscriptions/resourceGroups"},
                           {"field": "location", "notIn": "[parameters('listOfAllowedLocations')]"}]}, "then": {"effect": "deny"}},
         {"listOfAllowedLocations": {"type": "Array", "metadata": {"displayName": "Allowed locations"}}}, mode="All"))
    a(_d("96670d01-0a4d-4649-9c89-2d3abc0a5025", "Require a tag on resource groups", "Tags",
         "Enforces existence of a tag on resource groups.",
         {"if": {"allOf": [{"field": "type", "equals": "Microsoft.Resources/subscriptions/resourceGroups"},
                           {"field": "[concat('tags[', parameters('tagName'), ']')]", "exists": "false"}]}, "then": {"effect": "deny"}},
         _tag_param(), mode="All"))
    a(_d("0a914e76-4921-4c19-b460-a2d36003525a", "Audit resource location matches resource group location", "General",
         "Audit that the resource location matches its resource group location.",
         {"if": {"allOf": [{"field": "location", "notEquals": "global"},
                           {"field": "location", "notEquals": "[resourceGroup().location]"}]}, "then": {"effect": "audit"}}))
    a(_d("2a0e14a6-b0a6-4fab-991a-187a4f81c498", "Append a tag and its value to resources", "Tags",
         "Appends the specified tag and value when any resource which is missing this tag is created or updated.",
         {"if": {"field": "[concat('tags[', parameters('tagName'), ']')]", "exists": "false"},
          "then": {"effect": "append", "details": [{"field": "[concat('tags[', parameters('tagName'), ']')]", "value": "[parameters('tagValue')]"}]}},
         {**_tag_param(), **_TAGV}))
    a(_d("4f9dc7db-30c1-420c-b61a-e1d640128d26", "Add a tag to resources", "Tags",
         "Adds the specified tag and value when any resource missing this tag is created or updated (modify).",
         {"if": {"field": "[concat('tags[', parameters('tagName'), ']')]", "exists": "false"},
          "then": {"effect": "modify", "details": {"roleDefinitionIds": ["/providers/microsoft.authorization/roleDefinitions/b24988ac-6180-42a0-ab88-20f7382dd24c"],
                                                   "operations": [{"operation": "add", "field": "[concat('tags[', parameters('tagName'), ']')]", "value": "[parameters('tagValue')]"}]}}},
         {**_tag_param(), **_TAGV}))
    a(_d("726aca4c-86e9-4b04-b0c5-073027359532", "Add or replace a tag on resources", "Tags",
         "Adds or replaces the specified tag and value when any resource is created or updated (modify).",
         {"if": {"field": "[concat('tags[', parameters('tagName'), ']')]", "notEquals": "[parameters('tagValue')]"},
          "then": {"effect": "modify", "details": {"roleDefinitionIds": ["/providers/microsoft.authorization/roleDefinitions/b24988ac-6180-42a0-ab88-20f7382dd24c"],
                                                   "operations": [{"operation": "addOrReplace", "field": "[concat('tags[', parameters('tagName'), ']')]", "value": "[parameters('tagValue')]"}]}}},
         {**_tag_param(), **_TAGV}))
    a(_d("ea3f2387-9b95-492a-a190-fcdc54f7b070", "Inherit a tag from the resource group if missing", "Tags",
         "Adds the specified tag with its value from the parent resource group when any resource missing this tag is created or updated.",
         {"if": {"allOf": [{"field": "[concat('tags[', parameters('tagName'), ']')]", "exists": "false"},
                           {"value": "[empty(resourceGroup().tags[parameters('tagName')])]", "equals": False}]},
          "then": {"effect": "modify", "details": {"roleDefinitionIds": ["/providers/microsoft.authorization/roleDefinitions/b24988ac-6180-42a0-ab88-20f7382dd24c"],
                                                   "operations": [{"operation": "add", "field": "[concat('tags[', parameters('tagName'), ']')]", "value": "[resourceGroup().tags[parameters('tagName')]]"}]}}},
         _tag_param()))
    a(_d(None, "Deny deletion of resources (Vyomi denyAction sample)", "General",
         "Blocks DELETE on every resource of the chosen type.",
         {"if": {"field": "type", "equals": "[parameters('resourceType')]"}, "then": {"effect": "denyAction", "details": {"actionNames": ["delete"]}}},
         {"resourceType": {"type": "String", "metadata": {"displayName": "Resource type"}}}))
    a(_d(None, "Manual attestation required (Vyomi manual sample)", "General",
         "Resources of the chosen type stay in compliance state Unknown until an attestation is recorded.",
         {"if": {"field": "type", "equals": "[parameters('resourceType')]"}, "then": {"effect": "manual"}},
         {"resourceType": {"type": "String", "metadata": {"displayName": "Resource type"}}}))
    a(_ainex("2835b622-407b-4114-9198-6f7064cbe0dc", "Deploy default Microsoft IaaSAntimalware extension for Windows Server", "Compute",
             "Deploys a Microsoft IaaSAntimalware extension with a default configuration when a VM is not configured with the antimalware extension.",
             {"allOf": [{"field": "type", "equals": "Microsoft.Compute/virtualMachines"},
                        {"field": "Microsoft.Compute/virtualMachines/storageProfile.osDisk.osType", "equals": "Windows"}]},
             {"type": "Microsoft.Compute/virtualMachines/extensions",
              "existenceCondition": {"allOf": [{"field": "Microsoft.Compute/virtualMachines/extensions/publisher", "equals": "Microsoft.Azure.Security"},
                                               {"field": "Microsoft.Compute/virtualMachines/extensions/type", "equals": "IaaSAntimalware"}]},
              "roleDefinitionIds": ["/providers/Microsoft.Authorization/roleDefinitions/9980e02c-c2be-4d73-94e8-173b1dc7cf3c"],
              "deployment": {"properties": {"mode": "incremental", "template": {"resources": [
                  {"type": "Microsoft.Compute/virtualMachines/extensions", "apiVersion": "2023-03-01", "name": "[concat(parameters('vmName'), '/IaaSAntimalware')]",
                   "location": "[parameters('location')]",
                   "properties": {"publisher": "Microsoft.Azure.Security", "type": "IaaSAntimalware", "typeHandlerVersion": "1.3", "autoUpgradeMinorVersion": True}}]},
                  "parameters": {"vmName": {"value": "[field('name')]"}, "location": {"value": "[field('location')]"}}}}},
             eff="DeployIfNotExists"))
    return L


def _g(group, display, cat):
    return {"name": group, "category": cat, "displayName": display}


def _sets(defs: dict) -> list:
    byname = {d["properties"]["displayName"]: d["name"] for d in defs.values()}

    def ref(refid, display, groups, params=None):
        return {"policyDefinitionReferenceId": refid, "policyDefinitionId": _DEF + byname[display], "groupNames": groups,
                "parameters": params or {}}

    asb = [
        ref("storageAccountsRestrictNetwork", "Storage accounts should restrict network access", ["Azure_Security_Benchmark_v3.0_NS-1"]),
        ref("secureTransferStorage", "Secure transfer to storage accounts should be enabled", ["Azure_Security_Benchmark_v3.0_DP-3"]),
        ref("storageMinTls", "Storage accounts should have the specified minimum TLS version", ["Azure_Security_Benchmark_v3.0_DP-3"],
            {"minimumTlsVersion": {"value": "TLS1_2"}}),
        ref("storagePublicNetwork", "Storage accounts should disable public network access", ["Azure_Security_Benchmark_v3.0_NS-2"]),
        ref("kvSoftDelete", "Key vaults should have soft delete enabled", ["Azure_Security_Benchmark_v3.0_BR-2"]),
        ref("kvPurge", "Key vaults should have deletion protection enabled", ["Azure_Security_Benchmark_v3.0_BR-2"]),
        ref("kvFirewall", "Azure Key Vault should have firewall enabled", ["Azure_Security_Benchmark_v3.0_NS-2"]),
        ref("sqlPublic", "Public network access on Azure SQL Database should be disabled", ["Azure_Security_Benchmark_v3.0_NS-2"]),
        ref("sqlTde", "Transparent Data Encryption on SQL databases should be enabled", ["Azure_Security_Benchmark_v3.0_DP-5"]),
        ref("sqlAuditing", "Auditing on SQL server should be enabled", ["Azure_Security_Benchmark_v3.0_LT-3"]),
        ref("webHttps", "App Service apps should only be accessible over HTTPS", ["Azure_Security_Benchmark_v3.0_DP-3"]),
        ref("funcHttps", "Function apps should only be accessible over HTTPS", ["Azure_Security_Benchmark_v3.0_DP-3"]),
        ref("vmEncAtHost", "Virtual machines and virtual machine scale sets should have encryption at host enabled", ["Azure_Security_Benchmark_v3.0_DP-5"]),
        ref("nicNoPublicIp", "Network interfaces should not have public IPs", ["Azure_Security_Benchmark_v3.0_NS-1"]),
        ref("subnetNsg", "Subnets should be associated with a Network Security Group", ["Azure_Security_Benchmark_v3.0_NS-1"]),
        ref("acrNetwork", "Container registries should not allow unrestricted network access", ["Azure_Security_Benchmark_v3.0_NS-2"]),
        ref("defServers", "Azure Defender for servers should be enabled", ["Azure_Security_Benchmark_v3.0_LT-1"]),
        ref("defKeyVault", "Azure Defender for Key Vault should be enabled", ["Azure_Security_Benchmark_v3.0_LT-1"]),
        ref("defSql", "Azure Defender for Azure SQL Database servers should be enabled", ["Azure_Security_Benchmark_v3.0_LT-1"]),
    ]
    asb_groups = [_g("Azure_Security_Benchmark_v3.0_NS-1", "NS-1: Establish network segmentation boundaries", "Network Security"),
                  _g("Azure_Security_Benchmark_v3.0_NS-2", "NS-2: Secure cloud services with network controls", "Network Security"),
                  _g("Azure_Security_Benchmark_v3.0_DP-3", "DP-3: Encrypt sensitive data in transit", "Data Protection"),
                  _g("Azure_Security_Benchmark_v3.0_DP-5", "DP-5: Use customer-managed key option in data at rest encryption when required", "Data Protection"),
                  _g("Azure_Security_Benchmark_v3.0_BR-2", "BR-2: Protect backup and recovery data", "Backup and Recovery"),
                  _g("Azure_Security_Benchmark_v3.0_LT-1", "LT-1: Enable threat detection capabilities", "Logging and Threat Detection"),
                  _g("Azure_Security_Benchmark_v3.0_LT-3", "LT-3: Enable logging for security investigation", "Logging and Threat Detection")]
    cis = [
        ref("cis3_1", "Secure transfer to storage accounts should be enabled", ["CIS_Azure_1.3.0_3.1"]),
        ref("cis3_7", "Storage account public access should be disallowed", ["CIS_Azure_1.3.0_3.7"]),
        ref("cis3_8", "Storage accounts should restrict network access", ["CIS_Azure_1.3.0_3.8"]),
        ref("cis3_12", "Storage accounts should have the specified minimum TLS version", ["CIS_Azure_1.3.0_3.1"], {"minimumTlsVersion": {"value": "TLS1_2"}}),
        ref("cis4_1_1", "Auditing on SQL server should be enabled", ["CIS_Azure_1.3.0_4.1.1"]),
        ref("cis4_1_5", "Transparent Data Encryption on SQL databases should be enabled", ["CIS_Azure_1.3.0_4.1.5"]),
        ref("cis4_1_2", "Public network access on Azure SQL Database should be disabled", ["CIS_Azure_1.3.0_4.1.2"]),
        ref("cis5_1_5", "Azure Defender for servers should be enabled", ["CIS_Azure_1.3.0_2.1"]),
        ref("cis2_2", "Azure Defender for App Service should be enabled", ["CIS_Azure_1.3.0_2.2"]),
        ref("cis2_3", "Azure Defender for Azure SQL Database servers should be enabled", ["CIS_Azure_1.3.0_2.3"]),
        ref("cis2_5", "Azure Defender for Key Vault should be enabled", ["CIS_Azure_1.3.0_2.5"]),
        ref("cis8_4", "Key vaults should have soft delete enabled", ["CIS_Azure_1.3.0_8.4"]),
        ref("cis8_5", "Key vaults should have deletion protection enabled", ["CIS_Azure_1.3.0_8.4"]),
        ref("cis6_1", "Network security groups should not allow management ports from the internet (Vyomi)", ["CIS_Azure_1.3.0_6.1"]),
        ref("cis7_1", "Audit VMs that do not use managed disks", ["CIS_Azure_1.3.0_7.1"]),
        ref("cis9_2", "App Service apps should only be accessible over HTTPS", ["CIS_Azure_1.3.0_9.2"]),
    ]
    cis_groups = [_g("CIS_Azure_1.3.0_2.1", "2.1 Ensure that Azure Defender is set to On for Servers", "Security Center"),
                  _g("CIS_Azure_1.3.0_2.2", "2.2 Ensure that Azure Defender is set to On for App Service", "Security Center"),
                  _g("CIS_Azure_1.3.0_2.3", "2.3 Ensure that Azure Defender is set to On for Azure SQL Databases", "Security Center"),
                  _g("CIS_Azure_1.3.0_2.5", "2.5 Ensure that Azure Defender is set to On for Key Vault", "Security Center"),
                  _g("CIS_Azure_1.3.0_3.1", "3.1 Ensure that 'Secure transfer required' is set to 'Enabled'", "Storage Accounts"),
                  _g("CIS_Azure_1.3.0_3.7", "3.7 Ensure that 'Public access level' is disabled for storage accounts", "Storage Accounts"),
                  _g("CIS_Azure_1.3.0_3.8", "3.8 Ensure default network access rule for Storage Accounts is set to deny", "Storage Accounts"),
                  _g("CIS_Azure_1.3.0_4.1.1", "4.1.1 Ensure that 'Auditing' is set to 'On'", "Database Services"),
                  _g("CIS_Azure_1.3.0_4.1.2", "4.1.2 Ensure no SQL Databases allow ingress from the internet", "Database Services"),
                  _g("CIS_Azure_1.3.0_4.1.5", "4.1.5 Ensure that 'Data encryption' is set to 'On' on a SQL Database", "Database Services"),
                  _g("CIS_Azure_1.3.0_6.1", "6.1 Ensure that RDP access is restricted from the internet", "Networking"),
                  _g("CIS_Azure_1.3.0_7.1", "7.1 Ensure Virtual Machines are utilizing Managed Disks", "Virtual Machines"),
                  _g("CIS_Azure_1.3.0_8.4", "8.4 Ensure the key vault is recoverable", "Other Security Considerations"),
                  _g("CIS_Azure_1.3.0_9.2", "9.2 Ensure Web App redirects all HTTP traffic to HTTPS", "AppService")]
    plans = [ref(f"defender{i}", n, ["Vyomi_Defender_Plans"]) for i, n in enumerate([
        "Azure Defender for servers should be enabled", "Azure Defender for App Service should be enabled",
        "Azure Defender for Azure SQL Database servers should be enabled", "Azure Defender for Key Vault should be enabled",
        "Azure Defender for Storage should be enabled", "Azure Defender for Resource Manager should be enabled",
        "Azure Defender for DNS should be enabled", "Azure Defender for open-source relational databases should be enabled"])]

    def S(guid, name, desc, refs, groups, cat="Regulatory Compliance", params=None, source="microsoft-recalled"):
        g = guid or str(uuid.uuid5(_NS, "builtinset/" + name))
        return {"id": _SET + g, "name": g, "type": "Microsoft.Authorization/policySetDefinitions",
                "properties": {"policyType": "BuiltIn", "displayName": name, "description": desc + " (Vyomi subset: a labelled partial mapping, not the full initiative.)",
                               "metadata": {"category": cat, "version": "1.0.0", "vyomiSubset": True, "vyomiIdSource": source if guid else "vyomi"},
                               "parameters": params or {}, "policyDefinitions": refs, "policyDefinitionGroups": groups}}
    return [
        S("1f3afdf9-d0c9-4c3d-847f-89da613e70a8", "Microsoft cloud security benchmark (Vyomi subset)",
          "The Microsoft cloud security benchmark initiative represents the policies and controls implementing security recommendations defined in the benchmark.", asb, asb_groups),
        S("612b5213-9160-4969-8578-1518bd2a000c", "CIS Microsoft Azure Foundations Benchmark 1.3.0 (Vyomi subset)",
          "Policies mapped to the CIS Microsoft Azure Foundations Benchmark 1.3.0 controls Vyomi can evaluate.", cis, cis_groups),
        S(None, "Enable Microsoft Defender for Cloud plans (Vyomi)", "Audits that the workload protection plans are on.", plans,
          [_g("Vyomi_Defender_Plans", "Defender for Cloud workload protection plans", "Security Center")], cat="Security Center"),
    ]


_CACHE = {}


def definitions() -> dict:
    if "d" not in _CACHE:
        _CACHE["d"] = {d["name"]: d for d in _defs()}
    return _CACHE["d"]


def sets() -> dict:
    if "s" not in _CACHE:
        _CACHE["s"] = {s["name"]: s for s in _sets(definitions())}
    return _CACHE["s"]
