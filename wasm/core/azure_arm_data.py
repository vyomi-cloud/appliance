# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
# GENERATED from providers/azure_services.py RESOURCE_CATALOG (control-plane subset)
# by hand-dump; DO NOT EDIT. Re-dump if azure_services RESOURCE_CATALOG changes.
CATALOG = [{'key': 'vm', 'namespace': 'Microsoft.Compute', 'type': 'virtualMachines', 'api_version': '2023-09-01', 'defaults': {'properties': {'hardwareProfile': {'vmSize': 'Standard_B1s'}, 'storageProfile': {'imageReference': {'publisher': 'Canonical', 'offer': '0001-com-ubuntu-server-jammy', 'sku': '22_04-lts', 'version': 'latest'}}, 'osProfile': {'computerName': 'vm-demo', 'adminUsername': 'azureuser'}, 'provisioningState': 'Succeeded', 'vmId': '__UUID__'}}}, {'key': 'storage', 'namespace': 'Microsoft.Storage', 'type': 'storageAccounts', 'api_version': '2023-01-01', 'defaults': {'sku': {'name': 'Standard_LRS', 'tier': 'Standard'}, 'kind': 'StorageV2', 'properties': {'provisioningState': 'Succeeded', 'accessTier': 'Hot'}}}, {'key': 'sql', 'namespace': 'Microsoft.Sql', 'type': 'servers', 'api_version': '2023-05-01-preview', 'defaults': {'properties': {'administratorLogin': 'sqladmin', 'version': '12.0', 'state': 'Ready'}}}, {'key': 'servicebus', 'namespace': 'Microsoft.ServiceBus', 'type': 'namespaces', 'api_version': '2022-10-01-preview', 'defaults': {'sku': {'name': 'Standard', 'tier': 'Standard'}, 'properties': {'provisioningState': 'Succeeded', 'status': 'Active', 'serviceBusEndpoint': 'http://localhost:9000/azure-data/servicebus/__NAME__', 'messagingProtocol': 'REST (AMQP not supported in simulator)'}}}, {'key': 'cosmos', 'namespace': 'Microsoft.DocumentDB', 'type': 'databaseAccounts', 'api_version': '2024-05-15', 'defaults': {'kind': 'GlobalDocumentDB', 'properties': {'provisioningState': 'Succeeded', 'databaseAccountOfferType': 'Standard', 'consistencyPolicy': {'defaultConsistencyLevel': 'Session'}}}}, {'key': 'functionapp', 'namespace': 'Microsoft.Web', 'type': 'sites', 'api_version': '2023-12-01', 'defaults': {'kind': 'functionapp', 'properties': {'state': 'Running', 'runtime': 'python', 'enabled': True}}}, {'key': 'apim', 'namespace': 'Microsoft.ApiManagement', 'type': 'service', 'api_version': '2023-05-01-preview', 'defaults': {'sku': {'name': 'Developer', 'capacity': 1}, 'properties': {'provisioningState': 'Succeeded', 'publisherEmail': 'admin@cloudlearn.dev', 'publisherName': 'CloudLearn'}}}, {'key': 'vnet', 'namespace': 'Microsoft.Network', 'type': 'virtualNetworks', 'api_version': '2023-11-01', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'addressSpace': {'addressPrefixes': ['10.0.0.0/16']}, 'subnets': []}}}, {'key': 'nsg', 'namespace': 'Microsoft.Network', 'type': 'networkSecurityGroups', 'api_version': '2023-11-01', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'securityRules': []}}}, {'key': 'eventgrid', 'namespace': 'Microsoft.EventGrid', 'type': 'topics', 'api_version': '2024-06-01-preview', 'defaults': {'properties': {'inputSchema': 'EventGridSchema', 'publicNetworkAccess': 'Enabled', 'minimumTlsVersionAllowed': '1.2', 'disableLocalAuth': False, 'provisioningState': 'Succeeded'}}, 'endpoints': {'properties.endpoint': '/azure-data/eventgrid/__NAME__/api/events'}}, {'key': 'eventgrid_namespace', 'namespace': 'Microsoft.EventGrid', 'type': 'namespaces', 'api_version': '2023-12-15-preview', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'publicNetworkAccess': 'Enabled', 'topicSpacesConfiguration': {'state': 'Disabled'}}}}, {'key': 'eventgrid_systemtopic', 'namespace': 'Microsoft.EventGrid', 'type': 'systemTopics', 'api_version': '2022-06-15', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'topicType': '', 'source': ''}}}, {'key': 'eventgrid_domain', 'namespace': 'Microsoft.EventGrid', 'type': 'domains', 'api_version': '2024-06-01-preview', 'defaults': {'properties': {'inputSchema': 'EventGridSchema', 'publicNetworkAccess': 'Enabled', 'provisioningState': 'Succeeded'}}, 'endpoints': {'properties.endpoint': '/azure-data/eventgrid/__NAME__/api/events'}}, {'key': 'eventgrid_partnerconfiguration', 'namespace': 'Microsoft.EventGrid', 'type': 'partnerConfigurations', 'api_version': '2022-06-15', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'partnerAuthorization': {'defaultMaximumExpirationTimeInDays': 7}}}}, {'key': 'eventgrid_partnertopic', 'namespace': 'Microsoft.EventGrid', 'type': 'partnerTopics', 'api_version': '2022-06-15', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'activationState': 'ActivationRequested'}}}, {'key': 'eventgrid_partnerregistration', 'namespace': 'Microsoft.EventGrid', 'type': 'partnerRegistrations', 'api_version': '2022-06-15', 'defaults': {'properties': {'provisioningState': 'Succeeded'}}}, {'key': 'eventgrid_partnernamespace', 'namespace': 'Microsoft.EventGrid', 'type': 'partnerNamespaces', 'api_version': '2022-06-15', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'publicNetworkAccess': 'Enabled'}}}, {'key': 'keyvault', 'namespace': 'Microsoft.KeyVault', 'type': 'vaults', 'api_version': '2023-07-01', 'defaults': {'properties': {'tenantId': '00000000-0000-0000-0000-000000000000', 'sku': {'family': 'A', 'name': 'standard'}, 'accessPolicies': [], 'enabledForDeployment': False, 'enabledForDiskEncryption': False, 'enabledForTemplateDeployment': False, 'enableSoftDelete': True, 'softDeleteRetentionInDays': 90, 'enableRbacAuthorization': False, 'enablePurgeProtection': False, 'provisioningState': 'Succeeded'}}}, {'key': 'app', 'namespace': 'Microsoft.App', 'type': 'containerApps', 'api_version': '2024-03-01', 'defaults': {'kind': 'containerapps', 'properties': {'provisioningState': 'Succeeded', 'runningStatus': 'Running'}}}, {'key': 'appenv', 'namespace': 'Microsoft.App', 'type': 'managedEnvironments', 'api_version': '2024-03-01', 'defaults': {'kind': 'Managed', 'properties': {'provisioningState': 'Succeeded'}}}, {'key': 'appjob', 'namespace': 'Microsoft.App', 'type': 'jobs', 'api_version': '2024-03-01', 'defaults': {'properties': {'provisioningState': 'Succeeded'}}}, {'key': 'appconfiguration', 'namespace': 'Microsoft.AppConfiguration', 'type': 'configurationStores', 'api_version': '2024-05-01', 'defaults': {'sku': {'name': 'Standard'}, 'properties': {'provisioningState': 'Succeeded', 'disableLocalAuth': False, 'publicNetworkAccess': 'Enabled'}}}, {'key': 'dns', 'namespace': 'Microsoft.Network', 'type': 'dnsZones', 'api_version': '2018-05-01', 'defaults': {'location': 'global', 'properties': {'zoneType': 'Public'}}}, {'key': 'monitor', 'namespace': 'Microsoft.Insights', 'type': 'metricAlerts', 'api_version': '2018-03-01', 'defaults': {'location': 'global', 'properties': {'severity': 3, 'enabled': True, 'evaluationFrequency': 'PT1M', 'windowSize': 'PT5M'}}}, {'key': 'operationalinsights', 'namespace': 'Microsoft.OperationalInsights', 'type': 'workspaces', 'api_version': '2022-10-01', 'defaults': {'location': 'eastus', 'properties': {'sku': {'name': 'PerGB2018'}, 'retentionInDays': 30}}}, {'key': 'cognitiveservices', 'namespace': 'Microsoft.CognitiveServices', 'type': 'accounts', 'api_version': '2024-10-01', 'defaults': {'kind': 'OpenAI', 'sku': {'name': 'S0'}, 'properties': {'provisioningState': 'Succeeded', 'publicNetworkAccess': 'Enabled'}}}, {'key': 'role_definition', 'namespace': 'Microsoft.Authorization', 'type': 'roleDefinitions', 'api_version': '2022-04-01', 'defaults': {'properties': {'type': 'CustomRole', 'permissions': [{'actions': ['*'], 'notActions': []}], 'assignableScopes': ['/']}}}, {'key': 'rbac', 'namespace': 'Microsoft.Authorization', 'type': 'roleAssignments', 'api_version': '2022-04-01', 'defaults': {'properties': {'principalType': 'User', 'scope': ''}}}, {'key': 'appserviceplan', 'namespace': 'Microsoft.Web', 'type': 'serverfarms', 'api_version': '2023-12-01', 'defaults': {}}, {'key': 'deployment', 'namespace': 'Microsoft.Resources', 'type': 'deployments', 'api_version': '2021-04-01', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'mode': 'Incremental'}}}, {'key': 'acr', 'namespace': 'Microsoft.ContainerRegistry', 'type': 'registries', 'api_version': '2023-07-01', 'defaults': {'sku': {'name': 'Standard', 'tier': 'Standard'}, 'properties': {'provisioningState': 'Succeeded', 'adminUserEnabled': False, 'creationDate': '__NOW__', 'publicNetworkAccess': 'Enabled', 'zoneRedundancy': 'Disabled', 'policies': {'quarantinePolicy': {'status': 'disabled'}, 'trustPolicy': {'type': 'Notary', 'status': 'disabled'}, 'retentionPolicy': {'days': 7, 'status': 'disabled'}, 'exportPolicy': {'status': 'enabled'}}, 'encryption': {'status': 'disabled'}, 'dataEndpointEnabled': False, 'networkRuleBypassOptions': 'AzureServices'}}}, {'key': 'aks', 'namespace': 'Microsoft.ContainerService', 'type': 'managedClusters', 'api_version': '2024-09-02-preview', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'powerState': {'code': 'Running'}, 'kubernetesVersion': '1.29.2', 'currentKubernetesVersion': '1.29.2', 'dnsPrefix': '__NAME__-dns', 'fqdn': '__NAME__-__UUID__.hcp.azmk8s.io', 'nodeResourceGroup': 'MC_rg___NAME__', 'enableRBAC': True, 'agentPoolProfiles': [], 'networkProfile': {'networkPlugin': 'azure', 'networkPluginMode': 'overlay', 'loadBalancerSku': 'standard', 'serviceCidr': '10.0.0.0/16', 'dnsServiceIP': '10.0.0.10'}, 'autoUpgradeProfile': {'upgradeChannel': 'patch'}, 'namespaces': [{'name': 'default', 'status': 'Active'}, {'name': 'kube-system', 'status': 'Active'}, {'name': 'kube-public', 'status': 'Active'}, {'name': 'kube-node-lease', 'status': 'Active'}]}}}, {'key': 'nic', 'namespace': 'Microsoft.Network', 'type': 'networkInterfaces', 'api_version': '2023-11-01', 'defaults': {'properties': {'provisioningState': 'Succeeded', 'ipConfigurations': [{'name': 'ipconfig1', 'properties': {'privateIPAllocationMethod': 'Dynamic', 'privateIPAddress': '10.0.0.4'}}]}}}, {'key': 'rediscache', 'namespace': 'Microsoft.Cache', 'type': 'redis', 'api_version': '2024-03-01', 'defaults': {'sku': {'name': 'Basic', 'family': 'C', 'capacity': 0}, 'properties': {'provisioningState': 'Succeeded', 'redisVersion': '6.0', 'enableNonSslPort': False, 'hostName': '__NAME__.redis.cache.windows.net', 'sslPort': 6380, 'port': 6379, 'publicNetworkAccess': 'Enabled'}}}, {'key': 'dataexplorer', 'namespace': 'Microsoft.Kusto', 'type': 'clusters', 'api_version': '2023-08-15', 'defaults': {'sku': {'name': 'Standard_D11_v2', 'tier': 'Standard', 'capacity': 2}, 'properties': {'state': 'Running', 'provisioningState': 'Succeeded', 'uri': 'https://__NAME__.kusto.windows.net', 'dataIngestionUri': 'https://ingest-__NAME__.kusto.windows.net'}}}, {'key': 'portal_dashboard', 'namespace': 'Microsoft.Portal', 'type': 'dashboards', 'api_version': '2022-12-01-preview', 'defaults': {'location': 'global', 'properties': {'lenses': [], 'metadata': {}}}}]
# ^ 'appserviceplan' added by hand (v4 App Service console) for the azure_webapp_core engine's
# top-type guard; azure_webapp_core.py owns all Microsoft.Web/* semantics, so these `defaults`
# are unused. 'nic' (Microsoft.Network/networkInterfaces) added by hand (v4 NSG console) so a
# network security group's "Network interfaces" association tab has a real resource type to
# list (filtered by properties.networkSecurityGroup.id). 'rediscache' (Microsoft.Cache/redis)
# and 'dataexplorer' (Microsoft.Kusto/clusters) added by hand (v4 Monitor console) so the
# "Azure Cache for Redis" / "Azure Data Explorer Clusters" Insights pages have a real resource
# type to list — both are present in providers/azure_services.py RESOURCE_CATALOG too.
# list (filtered by properties.networkSecurityGroup.id). Re-add both if this file is re-dumped
# from providers/azure_services.py.
ROLES = [{'id': 'owner', 'name': 'Owner', 'properties': {'roleName': 'Owner', 'type': 'BuiltInRole', 'description': 'Full access to all resources', 'permissions': [{'actions': ['*'], 'notActions': []}]}}, {'id': 'contributor', 'name': 'Contributor', 'properties': {'roleName': 'Contributor', 'type': 'BuiltInRole', 'description': 'Create and manage all resources, but cannot grant access', 'permissions': [{'actions': ['*'], 'notActions': ['Microsoft.Authorization/*/Write', 'Microsoft.Authorization/*/Delete']}]}}, {'id': 'reader', 'name': 'Reader', 'properties': {'roleName': 'Reader', 'type': 'BuiltInRole', 'description': 'View all resources', 'permissions': [{'actions': ['*/read'], 'notActions': []}]}}, {'id': 'vm-contributor', 'name': 'Virtual Machine Contributor', 'properties': {'roleName': 'Virtual Machine Contributor', 'type': 'BuiltInRole', 'description': 'Manage VMs but not access', 'permissions': [{'actions': ['Microsoft.Compute/*'], 'notActions': []}]}}, {'id': 'storage-contributor', 'name': 'Storage Account Contributor', 'properties': {'roleName': 'Storage Account Contributor', 'type': 'BuiltInRole', 'description': 'Manage storage accounts', 'permissions': [{'actions': ['Microsoft.Storage/*'], 'notActions': []}]}}, {'id': 'sql-contributor', 'name': 'SQL DB Contributor', 'properties': {'roleName': 'SQL DB Contributor', 'type': 'BuiltInRole', 'description': 'Manage SQL databases', 'permissions': [{'actions': ['Microsoft.Sql/*'], 'notActions': []}]}}]
# v4 netsim (hand-added): the Microsoft.Network types the network engine (core/netsim/from_azure.py)
# needs to model real Azure routing/egress — UDR route tables, NAT gateways, public IPs, ASGs — and
# Network Watcher, whose ipFlowVerify / nextHop actions are answered by core/netsim (azure_arm_core
# _network_watcher). __PUBLICIP__ is expanded to an allocated public address on create.
CATALOG += [
    {'key': 'routetable', 'namespace': 'Microsoft.Network', 'type': 'routeTables', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded', 'routes': [], 'disableBgpRoutePropagation': False,
                                 'resourceGuid': '__UUID__'}}},
    {'key': 'disk', 'namespace': 'Microsoft.Compute', 'type': 'disks', 'api_version': '2023-04-02',
     'defaults': {'sku': {'name': 'Standard_LRS', 'tier': 'Standard'}, 'properties': {'provisioningState': 'Succeeded', 'diskState': 'Unattached',
                                                                                   'creationData': {'createOption': 'Empty'}, 'osType': None}}},
    {'key': 'loadbalancer', 'namespace': 'Microsoft.Network', 'type': 'loadBalancers', 'api_version': '2023-11-01',
     'defaults': {'sku': {'name': 'Standard', 'tier': 'Regional'}, 'properties': {'provisioningState': 'Succeeded', 'frontendIPConfigurations': [],
                                                                              'backendAddressPools': [], 'probes': [], 'loadBalancingRules': [],
                                                                              'inboundNatRules': [], 'outboundRules': [], 'resourceGuid': '__UUID__'}}},
    {'key': 'natgateway', 'namespace': 'Microsoft.Network', 'type': 'natGateways', 'api_version': '2023-11-01',
     'defaults': {'sku': {'name': 'Standard'}, 'properties': {'provisioningState': 'Succeeded', 'idleTimeoutInMinutes': 4,
                                                              'resourceGuid': '__UUID__'}}},
    {'key': 'publicip', 'namespace': 'Microsoft.Network', 'type': 'publicIPAddresses', 'api_version': '2023-11-01',
     'defaults': {'sku': {'name': 'Standard', 'tier': 'Regional'},
                  'properties': {'provisioningState': 'Succeeded', 'publicIPAllocationMethod': 'Static',
                                 'publicIPAddressVersion': 'IPv4', 'ipAddress': '__PUBLICIP__', 'idleTimeoutInMinutes': 4,
                                 'resourceGuid': '__UUID__'}}},
    {'key': 'asg', 'namespace': 'Microsoft.Network', 'type': 'applicationSecurityGroups', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded', 'resourceGuid': '__UUID__'}}},
    {'key': 'networkwatcher', 'namespace': 'Microsoft.Network', 'type': 'networkWatchers', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded'}}},
    # v4 vnets IP address management (hand-added): a Network Manager and its IPAM pools
    # (Microsoft.Network/networkManagers/{nm}/ipamPools/{pool}, a nested child reached through
    # the generic type/name alternation — same mechanic as registries/webhooks). Real allocation
    # (carving a non-overlapping CIDR block out of a pool for a vnet's "Allocate using IP
    # address pools" address space) is enforced in AzureArm._allocate_ipam_pool, not here.
    {'key': 'networkmanager', 'namespace': 'Microsoft.Network', 'type': 'networkManagers', 'api_version': '2024-05-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded', 'networkManagerScopeAccesses': ['Connectivity', 'SecurityAdmin']}}},
]
# Key Vault data-plane built-in roles (hand-added, v4 keyvaults RBAC enforcement — azure.
# keyvaults.access_configuration): a SEPARATE `dataActions`/`notDataActions` namespace from the
# `actions` the six roles above decide over — real Azure's own split (Owner/Contributor grant
# NO Key Vault data access by themselves once RBAC authorization is on; `_check_data_access` in
# azure_arm_core.py is the decision engine that reads it). Re-add if this file is re-dumped.
ROLES += [
    {'id': 'keyvault-administrator', 'name': 'Key Vault Administrator',
     'properties': {'roleName': 'Key Vault Administrator', 'type': 'BuiltInRole',
                    'description': 'Perform all data plane operations on a key vault and all objects in it.',
                    'permissions': [{'actions': [], 'notActions': [],
                                     'dataActions': ['Microsoft.KeyVault/vaults/*'], 'notDataActions': []}]}},
    {'id': 'keyvault-reader', 'name': 'Key Vault Reader',
     'properties': {'roleName': 'Key Vault Reader', 'type': 'BuiltInRole',
                    'description': "Read metadata of key vaults and its certificates, keys, and secrets. Cannot read sensitive values such as secret contents or key material.",
                    'permissions': [{'actions': [], 'notActions': [],
                                     'dataActions': ['Microsoft.KeyVault/vaults/keys/read',
                                                     'Microsoft.KeyVault/vaults/secrets/readMetadata/action',
                                                     'Microsoft.KeyVault/vaults/certificates/read'],
                                     'notDataActions': []}]}},
    {'id': 'keyvault-secrets-officer', 'name': 'Key Vault Secrets Officer',
     'properties': {'roleName': 'Key Vault Secrets Officer', 'type': 'BuiltInRole',
                    'description': 'Perform any action on the secrets of a key vault, except manage permissions.',
                    'permissions': [{'actions': [], 'notActions': [],
                                     'dataActions': ['Microsoft.KeyVault/vaults/secrets/*'], 'notDataActions': []}]}},
    {'id': 'keyvault-secrets-user', 'name': 'Key Vault Secrets User',
     'properties': {'roleName': 'Key Vault Secrets User', 'type': 'BuiltInRole',
                    'description': 'Read secret contents.',
                    'permissions': [{'actions': [], 'notActions': [],
                                     'dataActions': ['Microsoft.KeyVault/vaults/secrets/getSecret/action',
                                                     'Microsoft.KeyVault/vaults/secrets/readMetadata/action'],
                                     'notDataActions': []}]}},
    {'id': 'keyvault-crypto-officer', 'name': 'Key Vault Crypto Officer',
     'properties': {'roleName': 'Key Vault Crypto Officer', 'type': 'BuiltInRole',
                    'description': 'Perform any action on the keys of a key vault, except manage permissions.',
                    'permissions': [{'actions': [], 'notActions': [],
                                     'dataActions': ['Microsoft.KeyVault/vaults/keys/*'], 'notDataActions': []}]}},
    {'id': 'keyvault-crypto-user', 'name': 'Key Vault Crypto User',
     'properties': {'roleName': 'Key Vault Crypto User', 'type': 'BuiltInRole',
                    'description': 'Perform cryptographic operations using keys. Cannot manage or delete keys.',
                    'permissions': [{'actions': [], 'notActions': [],
                                     'dataActions': ['Microsoft.KeyVault/vaults/keys/read',
                                                     'Microsoft.KeyVault/vaults/keys/use/action'],
                                     'notDataActions': []}]}},
    {'id': 'keyvault-certificates-officer', 'name': 'Key Vault Certificates Officer',
     'properties': {'roleName': 'Key Vault Certificates Officer', 'type': 'BuiltInRole',
                    'description': 'Perform any action on the certificates of a key vault, except manage permissions.',
                    'permissions': [{'actions': [], 'notActions': [],
                                     'dataActions': ['Microsoft.KeyVault/vaults/certificates/*'], 'notDataActions': []}]}},
]
# v4 Subscriptions console gap sweep (hand-added): generic Microsoft.Authorization /
# Microsoft.Resources extension types that need no engine of their own beyond the generic
# CRUD this catalog already drives — policy definitions/assignments (azure_arm_core._policy_block
# enforces the real "Allowed locations" built-in on PUT) and deployment stacks (a deployment
# that cascade-deletes the resources it manages, azure_arm_core's PUT/DELETE deploymentStacks hooks).
CATALOG += [
    {'key': 'policydefinition', 'namespace': 'Microsoft.Authorization', 'type': 'policyDefinitions', 'api_version': '2021-06-01',
     'defaults': {'properties': {'policyType': 'Custom', 'mode': 'Indexed'}}},
    {'key': 'policysetdefinition', 'namespace': 'Microsoft.Authorization', 'type': 'policySetDefinitions', 'api_version': '2021-06-01',
     'defaults': {'properties': {'policyType': 'Custom'}}},
    {'key': 'policyassignment', 'namespace': 'Microsoft.Authorization', 'type': 'policyAssignments', 'api_version': '2022-06-01',
     'defaults': {'properties': {'enforcementMode': 'Default'}}},
    {'key': 'deploymentstack', 'namespace': 'Microsoft.Resources', 'type': 'deploymentStacks', 'api_version': '2024-03-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded', 'actionOnUnmanage': {'resources': 'delete'}}}},
]

# v4 AZ-02: user-assigned managed identities — a real resource; principalId/clientId minted at create
# (the __UUID__ tokens are expanded once per create) and RESOLVED onto every resource that attaches
# it (azure_arm_core._resolve_user_identities).
CATALOG += [
    {'key': 'userassignedidentity', 'namespace': 'Microsoft.ManagedIdentity', 'type': 'userAssignedIdentities', 'api_version': '2023-01-31',
     'defaults': {'properties': {'tenantId': '00000000-0000-0000-0000-000000000000', 'principalId': '__UUID__', 'clientId': '__UUID__'}}},
]

# v4 AZ-07 network services (hand-added): private endpoints, Bastion, Azure Firewall (+ policies, whose
# ruleCollectionGroups are nested children), DDoS plans. Semantics live in core/azure_netsvc_core.py.
CATALOG += [
    {'key': 'privateendpoint', 'namespace': 'Microsoft.Network', 'type': 'privateEndpoints', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded'}}},
    {'key': 'bastion', 'namespace': 'Microsoft.Network', 'type': 'bastionHosts', 'api_version': '2023-11-01',
     'defaults': {'sku': {'name': 'Standard'}, 'properties': {'provisioningState': 'Succeeded'}}},
    {'key': 'azurefirewall', 'namespace': 'Microsoft.Network', 'type': 'azureFirewalls', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded'}}},
    {'key': 'firewallpolicy', 'namespace': 'Microsoft.Network', 'type': 'firewallPolicies', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded', 'sku': {'tier': 'Standard'}, 'threatIntelMode': 'Alert'}}},
    {'key': 'ddosplan', 'namespace': 'Microsoft.Network', 'type': 'ddosProtectionPlans', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded', 'virtualNetworks': []}}},
]

# security-azure-behavior: IP Groups (referenced by firewall rules; evaluated by core/azure_firewall_eval.py)
CATALOG += [
    {'key': 'ipgroup', 'namespace': 'Microsoft.Network', 'type': 'ipGroups', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded', 'ipAddresses': [], 'firewalls': [], 'firewallPolicies': []}}},
]

# az-ref-gateway: WAF policies (CRUD of the policy document; custom rules are evaluated on the APIM gateway path by core/azure_waf_core.py).
CATALOG += [
    {'key': 'fdwafpolicy', 'namespace': 'Microsoft.Network', 'type': 'FrontDoorWebApplicationFirewallPolicies', 'api_version': '2022-05-01',
     'defaults': {'location': 'global', 'sku': {'name': 'Premium_AzureFrontDoor'}, 'properties': {'provisioningState': 'Succeeded', 'resourceState': 'Enabled',
                  'policySettings': {'enabledState': 'Enabled', 'mode': 'Prevention'}}}},
    {'key': 'appgwwafpolicy', 'namespace': 'Microsoft.Network', 'type': 'ApplicationGatewayWebApplicationFirewallPolicies', 'api_version': '2023-11-01',
     'defaults': {'properties': {'provisioningState': 'Succeeded', 'resourceState': 'Enabled', 'policySettings': {'state': 'Enabled', 'mode': 'Detection'}}}},
    {'key': 'cdnwafpolicy', 'namespace': 'Microsoft.Cdn', 'type': 'cdnWebApplicationFirewallPolicies', 'api_version': '2024-02-01',
     'defaults': {'location': 'global', 'sku': {'name': 'Standard_Microsoft'}, 'properties': {'provisioningState': 'Succeeded', 'resourceState': 'Enabled',
                  'policySettings': {'enabledState': 'Enabled', 'mode': 'Prevention'}}}},
]

# v4 AZ-07: Azure Front Door / CDN profiles (control plane). Semantics + children live in core/azure_netcfg_core.py.
CATALOG += [
    {'key': 'cdnprofile', 'namespace': 'Microsoft.Cdn', 'type': 'profiles', 'api_version': '2024-02-01',
     'defaults': {'location': 'global', 'sku': {'name': 'Standard_AzureFrontDoor'}, 'properties': {'provisioningState': 'Succeeded'}}},
]
