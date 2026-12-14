"""Vendor the canonical conformance cores into the Nano bundle.

Nano serves the `wasm/` folder as its web root (the repo source is never
exposed), but the page-side backend (nano-boot.js) must fetch the SAME proven
core modules the conformance suite runs against. So we COPY — never fork — the
canonical files from `core/` into `wasm/core/`, where they're reachable from the
web root. The copies are generated artifacts (like `wasm/fixtures/`): re-run this
after changing any core to keep the bundle in lock-step with the proven source.

Cores vendored (each green on host CPython AND Pyodide via tests/conformance/):
  core/object_store.py     -> the S3 data-plane seam
  core/s3_object_core.py   -> the S3 handler logic (native wire)
  core/nosql_store.py      -> the DynamoDB data-plane seam
  core/dynamodb_core.py    -> the DynamoDB handler logic (native wire)

Run:  python3 wasm/build_cores.py   (part of the bundle build, with build_fixtures.py)
"""
import json
import os
import ast
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "core")
OUT = os.path.join(HERE, "core")

CORES = [
    "object_store.py", "s3_object_core.py",        # S3
    "s3_tables_core.py", "s3_insights_core.py", "macie_core.py", "detective_core.py", "auditmanager_core.py", "signer_core.py", "s3_ext_core.py", "s3_vectors_core.py", "imagebuilder_core.py", "reservations_core.py", "networkmanager_core.py", "backup_core.py", "aws_governance_core.py", "verifiedpermissions_core.py", "securitylake_core.py", "fms_core.py", "acm_core.py", "acm_pca_core.py", "shield_core.py", "aws_config_core.py", "aws_config_rules_core.py", "aws_config_packs_core.py", "aws_config_adv_core.py", "aws_config_guard_core.py", "marketplace_core.py", "s3files_core.py", "ec2_metrics_core.py", "observability_core.py", "organizations_core.py", "qr_png.py",     # S3 Tables (s3tables REST) + Access Analyzer for S3 / Storage Lens (loaded by s3_object_core)
    "llm_core.py", "gcp_agentgov_core.py", "gcp_agentengine_core.py", "gcp_agentplatform_core.py",
    "ai_model_catalog.py", "ai_models_core.py", "bedrock_guardrails_core.py", "bedrock_ctl_core.py", "bedrock_build_core.py", "training_core.py", "import_core.py", "azure_openai_agents_core.py", "bedrock_agents_core.py", "code_sandbox_core.py", "agentcore_runtime_host.py", "cedar_wasm_shim.py", "agentcore_command_core.py", "agent_spec_core.py", "agentcore_ext_core.py", "knowledge_core.py", "opensearch_core.py", "redshift_core.py", "zeroetl_core.py",
    "dms_core.py",
    "backup_vaults_core.py",
    "nosql_store.py", "dynamodb_core.py",           # DynamoDB
    "dynamodb_expr.py",                             # DynamoDB expression engine (v4 C0: key/filter/condition/update/projection)
    "dax_core.py",                                  # DynamoDB Accelerator (DAX): clusters, subnet/parameter groups, cache engine
    "kms_keystore.py", "kms_core.py",               # KMS
    "k8s_tier_gate.py",                             # managed-Kubernetes tier gate (Pro/Max/Enterprise only)
    "kv_store.py", "secrets_core.py",               # Secrets Manager
    "sql_store.py", "mysql_dialect.py", "db_endpoints.py", "rds_core.py",                  # RDS
    "iam_store.py", "iam_core.py",                  # IAM
    "lease.py",                                     # universal lease engine (SQS visibility timeout + Service Bus peek-lock) — vendored VERBATIM; MUST precede sqs_core / azure_servicebus_core
    "public_origin.py", "messaging_store.py", "sqs_core.py", "sns_core.py",  # SQS + SNS (eventing)
    "rds_data_core.py",                             # RDS Data API (HTTP SQL over the relay)
    "gcp_project.py",                               # GCP: the one project (ID + number), request normalization + Resource Manager
    "gcp_storageinsights_core.py",                  # GCP: Storage Insights inventory reports + Anywhere Cache (used by gcp_storage_core)
    "gcp_storage_core.py",                          # GCP: GCS JSON API (native google-cloud-storage wire)
    "firestore_rules_core.py", "gcp_firestore_core.py", "gcp_datastore_core.py", "gcp_audit_core.py", "gcp_eventarc_core.py", "gcp_apigateway_core.py", "gcp_apigateway_gateway.py", "gcp_identityplatform_core.py", "gcp_hub_core.py",                        # GCP: Firestore REST (native google-cloud-firestore)
    "gcp_kms_import.py", "gcp_kms_core.py",                              # GCP: Cloud KMS REST (native google-cloud-kms)
    "gcp_secretmanager_core.py",                    # GCP: Secret Manager REST (native google-cloud-secret-manager)
    "gcp_pubsub_core.py",                           # GCP: Pub/Sub REST (native google-cloud-pubsub)
    "gcp_iam_core.py",                              # GCP: Cloud IAM REST (SA + policy eval)
    "gcp_asset_query_core.py",                      # GCP: Cloud Asset Inventory search query language (used by gcp_iam_core)
    "gcp_wif_core.py",                              # GCP: workload/workforce identity federation (providers, mapping, STS exchange)
    "gcp_trace_core.py",                            # GCP: Cloud Trace spans, Trace scopes, Log scopes
    "gcp_apphub_core.py", "gcp_clouddeploy_core.py", "gcp_backupdr_core.py", "gcp_cloudbuild_core.py", "gcp_binauthz_core.py", "gcp_bigquery_core.py",                           # GCP: App Hub applications (Application monitoring)
    "gcp_capacity_core.py", "gcp_commit_core.py", "gcp_servicehealth_core.py", "gcp_dlp_core.py", "gcp_computesim_core.py", "gcp_enrich_core.py",                   # GCP: simulated zonal capacity pools + Capacity advisor; CUDs, Migrate to VMs, Cloud TPU
    "gcp_osconfig_core.py",                         # GCP: VM Manager (OS Config patch jobs/deployments, OS policy assignments, VM extension policies)
    "gcp_hybrid_core.py",                           # GCP: BYOIP prefixes + Interconnect / VLAN attachments (control plane)
    "function_shims.py",                            # flask / functions_framework / azure.functions shims + request plumbing for function code
    "gcp_console_tabs.py",                          # GCP console resource-detail tabs (validation + records no engine models)
    "gcp_cloudsql_core.py",                         # GCP: Cloud SQL Admin REST (control plane)
    "gcp_posture_core.py", "gcp_security_core.py", "gcp_security_enforce.py", "gcp_privateca_core.py", "gcp_cel_core.py", "gcp_scc_core.py", "gcp_scc_v1_core.py", "gcp_dns_core.py", "gcp_functions_core.py", "gcp_wire_ext.py", "gcp_ext_specs.py", "gcp_compute_fill_core.py",                          # GCP: rule-based security posture findings over real VM/firewall/bucket state    "gcp_artifactregistry_core.py",                 # GCP: Artifact Registry REST v1 (repositories, packages, versions, tags, docker images)
    "gcp_compute_core.py",                          # GCP: Compute Engine networking REST v1 (VPC networks, subnets, firewalls, routes, addresses)
    "instance_catalog.py", "compute_sizes.py",                          # real cloud instance-type catalog (GCP machine type shapes) — gcp_compute_instances_core depends on it
    "gcp_compute_ext_core.py",                      # GCP Compute extensions: resource policies/schedulers, reservations, sole-tenant, storage pools, NEGs, Recommender
    "gcp_compute_instances_core.py",                # GCP: Compute Engine REST v1 (instances, disks, images, templates, groups, health checks — control plane)
    "gcp_orgpolicy_core.py", "gcp_resourcemanager_core.py",                 # (orgpolicy: Org Policy v2 inheritance/effective/gate, imported by resourcemanager + iam) # GCP: Resource Manager (project, tags, essential contacts, org policies) — IAM & Admin
    "gcp_pam_core.py",                             # GCP: Privileged Access Manager entitlements — IAM & Admin
    "azure_netaccess.py", "azure_diag_pipeline.py", "azure_blob_core.py",                           # Azure: Blob REST (native azure-storage-blob)
    "azure_cosmos_core.py",                         # Azure: Cosmos DB SQL/Core API (native azure-cosmos)
    "azure_keyvault_secrets_core.py",               # Azure: Key Vault secrets (native azure-keyvault-secrets)
    "azure_keyvault_keys_core.py", "azure_purview_core.py", "azure_managedhsm_core.py",                  # Azure: Key Vault keys (native azure-keyvault-keys)
    "azure_keyvault_certificates_core.py",          # Azure: Key Vault certificates (native azure-keyvault-certificates)
    "scheduler_core.py",                            # AWS: EventBridge Scheduler (schedules, schedule groups) — the router imports it
    "azure_queue_core.py",                          # Azure: Storage Queue (native azure-storage-queue)
    "azure_table_core.py",                          # Azure: Table Storage (native azure-data-tables)
    "azure_servicebus_core.py",                     # v2.5.0 Azure: Service Bus topics (pub/sub fan-out — SNS/Pub-Sub peer)
    "azure_servicebus_rules.py",                    # v4: Service Bus subscription rules (SQL + correlation filters), shared by REST + AMQP
    "amqp10.py",                                    # v4: AMQP 1.0 protocol engine (substrate-free; Nano carries it over the relay's WebSocket bridge)
    "azure_servicebus_amqp.py",                     # v4: Service Bus AMQP dialect ($cbs, $management, sessions, locks) on the shared MessagingStore
    "azure_cmk_core.py", "azure_sql_security_core.py", "azure_storage_svc_core.py", "azure_sql_ext_core.py", "azure_sql_mirror_core.py", "azure_sql_core.py",                            # v2.6.0 Azure: SQL data plane on the SqlStore seam (RDS/Cloud SQL peer)
    "azure_iam_core.py",                            # v2.6.0 Azure: RBAC checkAccess decision core (IAM/testIamPermissions peer)
    "azure_acr_core.py",                            # v4: Container Registry repository data plane (OCI v2 + ACR v1 REST)
    "azure_graph_ext_core.py", "azure_graph_core.py", "azure_cdn_edge_core.py",                          # v4: Microsoft Graph (Entra ID: users/groups/apps/service principals/domains/admin units)
    "eventbridge_core.py", "eventbridge_schemas_core.py", "eventbridge_partner_core.py",                          # v2.6.0 AWS: EventBridge event-bus data plane (rules → SQS delivery)
    "lambda_sdk.py",                               # boto3/os/botocore.exceptions a Lambda handler may import in the Nano sandbox (inert without a registered transport)
    "lambda_core.py",                              # v2.6.0 AWS: Lambda serverless invoke (sandboxed Python runtime)
    "gateway_common.py", "apigateway_gateway.py", "identity_core.py", "identity_native.py", "waf_core.py", "securityir_core.py",  # identity_core: Cognito/WAFv2/Cognito-Identity wire adapter (moto on the appliance when installed); identity_native: the pure-Python engine Nano runs
      # shared cross-cloud gateway primitives + AWS REST (v1) data plane enforcement
    "apigateway_core.py",                          # v2.7.0 AWS: API Gateway data plane (routing + MOCK/Lambda-proxy integrations)
    "cost_model.py", "ce_core.py", "vpc_encryption_core.py", "savingsplans_core.py", "ec2_ultraservers_core.py", "cloudfront_keys_core.py", "rds_restore_core.py", "appautoscaling_core.py",                                # list prices -> the space cost-savings metrics (pure data)
    "kinesis_core.py",                             # AWS: Kinesis Data Streams (shards, records, iterators, consumers)
    "apigatewayv2_core.py",                        # AWS: API Gateway V2 control plane
    "event_bus_engine.py", "apigatewayv2_gateway.py",                     # AWS: API Gateway V2 data plane (authorizers, throttling, CORS, Lambda proxy)
    "autoscaling_core.py",                          # AWS: Auto Scaling groups (CloudWatch alarm actions)
    "elbv2_core.py",                                # AWS: Elastic Load Balancing v2 control plane — native Query wire + console REST
    "ram_core.py",                                  # AWS: Resource Access Manager (subnet/SG resource shares)
    "aws_eks_core.py", "aws_eks_auth.py",           # AWS: Amazon EKS control plane (degrades to a native ServiceUnavailable without the k3s runtime)
    "dlm_core.py",                                   # AWS: Data Lifecycle Manager (scheduled EBS snapshot policies)
    "ssh_access_core.py",                          # SSH/shell access: EC2 Instance Connect, SSM sessions, GCE ssh-keys, web-shell records
    "ssm_core.py",                                 # AWS: Systems Manager (Parameter Store, documents, Run Command, windows, baselines)
    "gcp_inframanager_core.py",                    # GCP: Infrastructure Manager (config.googleapis.com v1: deployments, revisions, previews; apply via the native Google routes)
    "gcp_cloudscheduler_core.py",                  # expansion GCP: Cloud Scheduler (jobs, cron, pause/resume/run)
    "gcp_iamcredentials_core.py",                  # expansion GCP: IAM Service Account Credentials (access/ID tokens, signBlob, signJwt)
    "gcp_compute_core.py",                         # Compute Engine REST for gcloud compute (networks, subnets, firewalls, instances)
    "gcp_vertex_core.py",                          # expansion GCP: Vertex AI control plane (endpoints, models, datasets, jobs, indexes, feature store, metadata, Workbench, Model Garden)
    "gcp_redis_core.py",                           # expansion GCP: Memorystore for Redis (instances, failover, upgrade, import/export, operations)
    "gcp_monitoring_core.py",                      # expansion GCP: Cloud Monitoring (alert policies, channels, metrics, time series, uptime checks)
    "gcp_gke_dataplane_core.py",                   # expansion GCP: Kubernetes Engine data plane (Workloads, Services, Secrets, Storage… per cluster)
    "gcp_container_core.py",                       # expansion GCP: Kubernetes Engine (clusters, node pools, operations)
    "gcp_logging_core.py",                         # GCP: Cloud Logging REST v2 (entries, sinks, log-based metrics, log buckets/views)
    "gcp_run_core.py",                             # GCP: Cloud Run Admin API v2 (services, jobs, worker pools, domain mappings) — backs /functions
    "cloudtrail_events_core.py",
    "iam_events_core.py",                          # IAM management-event history (GCP Cloud Audit Logs / Azure Activity Log views)                   # CloudTrail LookupEvents audit ring (ai-approvals lane)
    "stepfunctions_core.py",                       # AWS: Step Functions (ASL interpreter, executions, activities)
    "cloudformation_core.py", "cloudformation_stacksets_core.py", "cloudformation_registry_core.py",                      # AWS: CloudFormation (stacks, change sets, stack sets — provisions through s3/ddb/sns/sqs/iam)
    "cloudwatch_core.py",                          # AWS CloudWatch: metrics / alarms / dashboards (rpc-v2-cbor + JSON + Query wire)
    "vpc_vpn_core.py",
    "vpc_extras_core.py", "mgn_core.py", "vpc_lattice_core.py", "vpc_lattice_dataplane.py", "ec2_ops_core.py", "xray_core.py", "xray_admin_core.py", "otel_bridge.py", "agentcore_eval_core.py", "agentcore_gateway_targets.py", "ec2_gap_core.py", "cloudfront_dist_core.py", "rds_gap_core.py", "apigateway_gap_core.py", "ssm_gap_core.py", "glue_catalog_core.py", "ec2_instance_connect_core.py", "dms_gap_core.py",
    "netfw_core.py",
    "dnsfw_core.py",
    "vpc_core.py",                                 # v2.8.0 AWS: VPC network-simulation data plane (reachability analyzer)
    "aws_console_detail.py",                       # AWS console resource-detail tab model (shared with offline routes/aws_console_detail.py)
    "logs_core.py",                                # expansion AWS: CloudWatch Logs (log groups/streams/events/insights) — vendored VERBATIM
    "persistent_store.py",                          # v2.4.0: file-backed (sqlite) substrate — the anti-drift gate
    "nano_triggers.py",                             # Nano: Eventarc / Event Grid delivery + /gcf and function-app data planes (in-browser)
    "aws_wire_router.py",                            # native-wire front door (relay/bridge)
    "azure_cognitiveservices_core.py",             # expansion Azure: AI services (Microsoft.CognitiveServices accounts, deployments, keys) — vendored VERBATIM
    "azure_monitor_core.py",                      # expansion Azure: Monitor (Microsoft.Insights action groups, alerts, autoscale) — vendored VERBATIM
    "azure_dns_core.py",                          # expansion Azure: DNS (Microsoft.Network/dnsZones, record sets) — vendored VERBATIM
    "azure_operationalinsights_core.py",          # expansion Azure: Log Analytics (Microsoft.OperationalInsights workspaces, saved searches, tables) — vendored VERBATIM
    "azure_appconfiguration_core.py",             # expansion Azure: App Configuration (stores, key-values, snapshots) — vendored VERBATIM
    "azure_app_core.py",                            # expansion Azure: Container Apps (Microsoft.App: environments, apps, revisions, jobs) — vendored VERBATIM
    "nano_vm_runtime_core.py",                      # Nano: Container Apps replicas / guest views / SSM sessions as processes + scripts in the in-browser VM — VERBATIM
    "azure_cost_core.py",                          # expansion Azure: Cost Management + Consumption (query/alerts/exports/budgets over real inventory) — vendored VERBATIM
    "azure_webapp_core.py",                         # Azure: App Service (Microsoft.Web: web apps + function apps by kind, serverfarms) — vendored VERBATIM
    "azure_eventgrid_core.py",                      # v4: Azure Event Grid event subscriptions (topic-scoped extension resource)
    "azure_health_core.py",                         # v4: Resource health + Advisor, imported by azure_arm_core
    "azure_deploy_core.py", "azure_tf_hcl.py", "azure_tf_core.py",   # v4: ARM template deployment engine + azurerm (Terraform) export/import
    "azure_templates_core.py",                      # v4: Export template (ARM -> Bicep/Terraform), lazily imported by azure_arm_core
    "azure_storage_ext_core.py",                    # v4: storage keys rotation + route endpoints — before azure_arm_core
    "azure_policy_core.py", "azure_policy_builtins.py", "azure_policy_ext_core.py", "azure_defender_ext_core.py", "azure_netsvc_core.py", "azure_pcap_core.py", "azure_workbooks_core.py", "azure_rgtools_core.py", "azure_netcfg_core.py", "azure_webnet_core.py", "azure_webauth_core.py", "azure_aksmon_core.py", "azure_streamanalytics_core.py", "ci_core.py", "azure_acr_tasks_core.py", "azure_entra_tokens_core.py", "azure_apim_expr_core.py", "azure_waf_core.py", "azure_apim_gateway_core.py", "azure_tasks_core.py", "aws_codeconn_core.py", "lambda_cicd_core.py", "k8s_render.py", "azure_flux_core.py", "azure_webdeploy_core.py", "azure_kudu_core.py", "azure_diagnose_core.py", "azure_nm_engine_core.py", "azure_lb_core.py", "azure_disks_core.py", "azure_compute_disks_vm.py",  # v4: Azure Policy, network services (private endpoints/Bastion/Firewall/DDoS/flow logs), Deployment Center — before azure_arm_core
    "azure_firewall_eval.py", "azure_sentinel_core.py",
    "azure_cfgext_core.py",
    "azure_backup_core.py",
    "azure_sqlbackup_core.py",
    "azure_dpbackup_core.py",
    "azure_support_core.py",                        # v4: Microsoft.Support support requests filed with Vyomi
    "azure_promql.py",                              # v4: PromQL-subset evaluator behind Prometheus rule groups + KEDA prometheus trigger — before azure_alerts_core
    "azure_alerts_core.py",                         # v4: Azure Monitor alert evaluation + processing rules (Microsoft.AlertsManagement) — after monitor/operationalinsights, before azure_arm_core
    "azure_monitorproducts_core.py", "azure_devsimplified_core.py",                # v4: Azure Monitor workspaces (Managed Prometheus) + Managed Grafana control plane — before azure_arm_core
    "azure_files_core.py",
    "azure_search_sources_core.py", "azure_search_vector_core.py", "azure_search_core.py",
    "azure_storagemover_core.py",
    "azure_marketplace_core.py",
    "azure_billing_ext_core.py",
    "azure_locks_core.py",                          # v4: Management locks (Microsoft.Authorization/locks, scoped to ANY resource)
    "k8s_yaml.py",                                  # v4: dependency-free YAML reader for Kubernetes manifests (AKS kubectl)
    "azure_aks_k8s_core.py",                        # v4: AKS Kubernetes object store + kubectl subset behind runCommand
    "kube_state_core.py",                           # v4: cloud-agnostic Kubernetes state + KubeBackend seam (imported by azure_arm_core/gcp_container_core; the k3s runtime is NOT here)
    "azure_aks_ext_core.py",                        # v4: AKS extensions + KEDA add-on/operator over the object store — before azure_cfgext_core/azure_arm_core
    "azure_webhost_core.py", "azure_autoscale_core.py",   # v4: App Service front door/app host + autoscale engine — after azure_webapp_core/kudu/webnet
    "kubescape_catalog.py",                         # v4: Kubescape control metadata (GENERATED, regolibrary Apache-2.0)
    "vuln_scan_core.py", "secscan_core.py", "ecr_core.py", "malware_scan_core.py", "schedule_core.py",         # v4: image vulnerability engine + Security Hub / GuardDuty / Defender alerts / SCC-lite detector (Nano = same pure-Python engines)
    "kubescape_core.py",                            # v4: Kubescape result mapping + scanner seam (Nano: OPA-wasm evaluator)
    "azure_security_core.py", "azure_attackpath_core.py", "azure_security_automations_core.py",                       # v4: Microsoft Defender for Cloud (Microsoft.Security), live over the ARM state
    "azure_keyvault_x509_core.py",          # Azure Key Vault certificates (real self-signed X.509 + RSA) — vendored VERBATIM
    "azure_arm_ext_core.py",                        # Azure ARM: locks, managed identity, resource health, NICs/public IPs, schedules, run commands, restore points — vendored VERBATIM
    "azure_mgmt_groups_core.py", "azure_arm_data.py", "azure_arm_core.py",       # Azure ARM control plane (native /subscriptions/* wire)
    "console_conformance.py",                       # console-next capability manifest: per-service conformance signal (pure, `os` only)
    "nano_events.py",                               # per-resource cloudsim event/activity log (recorded on every mutating dispatch; MUST precede nano_registry which imports it)
    "nano_registry.py",                             # shared in-context store registry (console adapter + relay router draw from ONE set)
    "nano_persist.py",                              # store serialize/restore + cross-context sync (persistence + console↔SDK parity)
]

# Core SUB-PACKAGES vendored as directories (wasm/core/<pkg>/…). Every file must also be listed in
# the CORE_PKGS array of each JS loader (nano-boot.js + the relay loaders) — check_core_pkgs().
CORE_PKGS = ['tf_export/__init__.py', 'tf_export/core.py', 'tf_export/hcl.py', 'tf_export/graph.py', 'tf_export/wire_clients.py', 'tf_export/hcl_parse.py', 'tf_export/apply.py', 'tf_export/aws_apply.py', 'tf_export/aws_apply2.py', 'tf_export/aws_apigw.py', 'tf_export/aws_compute.py', 'tf_export/aws_data.py', 'tf_export/aws_dynamodb.py', 'tf_export/aws_iam.py', 'tf_export/aws_kms.py', 'tf_export/aws_lambda.py', 'tf_export/aws_messaging.py', 'tf_export/aws_network.py', 'tf_export/aws_ops.py', 'tf_export/aws_storage.py', 'netsim/__init__.py', 'netsim/model.py', 'netsim/evaluate.py', 'netsim/from_aws.py', 'netsim/from_gcp.py', 'netsim/from_azure.py', 'netsim/flowlogs.py', 'netsim/mirror.py', 'netsim/enforce.py']

# Cores vendored byte-for-byte (no GENERATED header): the service gate requires the
# Nano copy of a new service's engine to be identical to core/.
VERBATIM = {"lease.py", "ssh_access_core.py", "gcp_vertex_core.py", "gcp_monitoring_core.py", "cloudwatch_core.py", "apigatewayv2_core.py", "logs_core.py", "elbv2_core.py", "ssm_core.py", "stepfunctions_core.py", "gcp_cloudscheduler_core.py", "gcp_container_core.py", "gcp_iamcredentials_core.py", "gcp_redis_core.py", "gcp_artifactregistry_core.py", "azure_app_core.py", "nano_vm_runtime_core.py", "azure_appconfiguration_core.py", "azure_cognitiveservices_core.py", "azure_dns_core.py", "azure_monitor_core.py", "azure_operationalinsights_core.py", "azure_alerts_core.py", "azure_cost_core.py", "azure_webapp_core.py"}

HEADER = ("# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.\n"
          "# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py\n")


# Relay loaders whose CORES list is fetched into the Pyodide FS. Every top-level
# `from core.X import` in a listed module MUST also be listed, or the browser boot
# raises ImportError (this guard exists because relay-shared-worker.js once lagged
# aws_wire_router's new GCP/Azure imports and broke Start-tunnel in production).
_RELAY_LOADERS = ["relay/relay-shared-worker.js", "relay/nano-endpoint.html"]
def _load_time_imports(tree):
    """Import statements that run when the module is imported: the module body
    and the bodies of top-level try/except, if/else and with blocks, but not
    function or class bodies (those load on demand)."""
    stack = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        elif isinstance(node, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            stack += node.body + node.orelse + node.finalbody + [x for h in node.handlers for x in h.body]
        elif isinstance(node, (ast.If, ast.With)):
            stack += node.body + getattr(node, "orelse", [])


def _cores_in(js_text):
    """Extract the .py filenames from a loader's `const CORES = [ ... ]` block."""
    m = re.search(r"const CORES\s*=\s*\[(.*?)\]", js_text, re.S)
    return set(re.findall(r'"([a-z0-9_]+\.py)"', m.group(1))) if m else set()


def _deps_of(module_py):
    """Core modules core/<module_py> imports at load time (as X.py), including
    the Pyodide fallbacks inside top-level `try: from core import x / except
    ImportError: import x` blocks: azure_arm_core's six such imports were
    missed by the old regex (indented = "lazy") and broke the relay in v3.0.18+."""
    tree = ast.parse(open(os.path.join(SRC, module_py)).read())
    deps = set()
    for node in _load_time_imports(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == "core":
                deps |= {f"{a.name}.py" for a in node.names}
            elif node.module and node.module.startswith("core."):
                deps.add(node.module.split(".")[1] + ".py")
            elif node.module and node.level == 0:
                deps.add(node.module.split(".")[0] + ".py")      # flat fallback: from x import y
        else:
            for a in node.names:
                name = a.name.split(".")
                deps.add((name[1] if name[0] == "core" and len(name) > 1 else name[0]) + ".py")
    return deps


def check_relay_cores():
    """Fail the build if any relay CORES list is not import-closed."""
    problems = []
    for loader in _RELAY_LOADERS:
        path = os.path.join(HERE, loader)
        if not os.path.exists(path):
            continue
        listed = _cores_in(open(path).read())
        if not listed:
            continue
        for mod in list(listed):
            if not os.path.exists(os.path.join(SRC, mod)):
                continue
            missing = _deps_of(mod) - listed
            # only flag deps that are actually core modules (exist in core/)
            missing = {d for d in missing if os.path.exists(os.path.join(SRC, d))}
            for d in sorted(missing):
                problems.append(f"  {loader}: '{mod}' imports '{d}' but it's not in the CORES list")
    if problems:
        print("\nRELAY CORES DRIFT — these loaders will ImportError at browser boot:")
        print("\n".join(problems))
        print("Add the missing modules to the loader's CORES list.")
        raise SystemExit(1)
    print("relay CORES lists are import-closed ✓")


def check_core_pkgs():
    """Every vendored sub-package file must be fetched by every Pyodide loader."""
    problems = []
    for loader in ["nano-boot.js"] + _RELAY_LOADERS:
        path = os.path.join(HERE, loader)
        if not os.path.exists(path):
            continue
        m = re.search(r"const CORE_PKGS\s*=\s*\[(.*?)\]", open(path).read(), re.S)
        listed = set(re.findall(r'"([a-z0-9_/]+\.py)"', m.group(1))) if m else set()
        problems += [f"  {loader}: CORE_PKGS lacks '{f}'" for f in CORE_PKGS if f not in listed]
    if problems:
        print("\nCORE_PKGS DRIFT — these loaders won't fetch a vendored sub-package file:")
        print("\n".join(problems))
        raise SystemExit(1)
    print("CORE_PKGS lists are complete ✓")


def _expansion_cores():
    """Cores of services built by the expansion agent (services/manifests/*.json).
    The service gate requires their Nano copy to be BYTE-IDENTICAL to core/, so they are
    vendored without the GENERATED header (the file is the canonical source verbatim)."""
    import glob
    import json
    out = set()
    for f in glob.glob(os.path.join(ROOT, "services", "manifests", "*.json")):
        try:
            out.add(os.path.basename(json.load(open(f)).get("core", "")))
        except Exception:
            pass
    out.discard("")
    return out


NANO_BACKENDS = os.path.join(HERE, "fixtures", "nano-backends.json")


def _category(store):
    if store.startswith("gcp_") or store == "gcs":
        return "gcp"
    if store.startswith("az_"):
        return "azure"
    return "core" if store == "events" else "aws"


def nano_backends():
    """Nano's backend services = the engine stores core/nano_registry.py builds (plain
    state namespaces aren't backends), plus the Pyodide runtime they run in. Written to
    fixtures/nano-backends.json for the Service status cards (wasm/sw.js), so the list
    is the registry's own, release after release."""
    import importlib
    import types
    sys.path.insert(0, HERE)
    for m in [m for m in sys.modules if m == "core" or m.startswith("core.")]:
        del sys.modules[m]
    reg = importlib.import_module("core.nano_registry").get()
    out = [{"name": "runtime", "label": "Pyodide runtime", "category": "core"}]
    for key, store in reg.items():
        if isinstance(store, types.SimpleNamespace):
            continue
        # The row shows the backend itself (as offline names its containers); the card's
        # icon already says which cloud service it serves.
        out.append({"name": key, "label": type(store).__name__, "category": _category(key)})
    return out


def write_nano_backends():
    with open(NANO_BACKENDS, "w") as f:
        json.dump(nano_backends(), f, indent=1)
        f.write("\n")


def check_nano_backends():
    want = nano_backends()
    try:
        have = json.load(open(NANO_BACKENDS))
    except (OSError, ValueError):
        have = None
    if have != want:
        sys.exit("wasm/fixtures/nano-backends.json is stale: run python3 wasm/build_cores.py")
    print(f"nano-backends.json lists all {len(want)} Nano backends \u2713")


# Faithful IAM (docs/architecture/v4.0/IAM-ENGINE-CONTRACT.md). core/iam_engine/*.py and core/iam_catalog/<cloud>/*.json are vendored BYTE-FOR-BYTE
# but are NOT in CORES / CORE_PKGS: nano-boot and the relay never fetch them at boot. wasm/nano-iam-hook.js loads the engine on the first request
# of a space whose enforcement is not `off`, and each service catalog on first use (manifest.json is the list; no hand-kept JS list to drift).
IAM_ENGINE_SRC = os.path.join(SRC, "iam_engine")
IAM_CATALOG_SRC = os.path.join(SRC, "iam_catalog")
IAM_MANIFEST = os.path.join(OUT, "iam_engine", "manifest.json")
# Host adapters outside the package (state + principal from the stores); vendored when present, mounted by the hook at /core/<name>.
IAM_CORE_EXTRAS = [n + ".py" for n in ("iam_state_adapters", "iam_state_nano", "iam_resource_policies", "iam_governance")]      # (built, not literal names: test_nano_core_manifest scans this file for the CORES list)


def iam_files():
    """(engine .py names, {cloud: [service stems]}) as found in core/."""
    engine = sorted(f for f in os.listdir(IAM_ENGINE_SRC) if f.endswith(".py")) if os.path.isdir(IAM_ENGINE_SRC) else []
    cats = {}
    if os.path.isdir(IAM_CATALOG_SRC):
        for cloud in sorted(os.listdir(IAM_CATALOG_SRC)):
            d = os.path.join(IAM_CATALOG_SRC, cloud)
            if os.path.isdir(d):
                cats[cloud] = sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json"))
    return engine, cats


def iam_extras():
    return [f for f in IAM_CORE_EXTRAS if os.path.exists(os.path.join(SRC, f))]


def iam_manifest(engine, cats):
    """`digest` (sha256 over every catalog's bytes) is the IndexedDB cache key of the Nano hook: a changed catalog invalidates its copy."""
    import hashlib
    h = hashlib.sha256()
    for cloud, svcs in cats.items():
        for s in svcs:
            h.update(f"{cloud}/{s}\0".encode())
            h.update(open(os.path.join(IAM_CATALOG_SRC, cloud, s + ".json"), "rb").read())
    return json.dumps({"engine": engine, "catalogs": cats, "core": iam_extras(), "digest": h.hexdigest()[:16]}, indent=1, sort_keys=True) + "\n"


def vendor_iam():
    import shutil
    engine, cats = iam_files()
    shutil.rmtree(os.path.join(OUT, "iam_engine"), ignore_errors=True)
    shutil.rmtree(os.path.join(OUT, "iam_catalog"), ignore_errors=True)
    os.makedirs(os.path.join(OUT, "iam_engine"), exist_ok=True)
    for f in engine:
        shutil.copyfile(os.path.join(IAM_ENGINE_SRC, f), os.path.join(OUT, "iam_engine", f))
    os.makedirs(os.path.join(OUT, "iam_engine"), exist_ok=True)
    for f in IAM_CORE_EXTRAS:                 # clear stale copies, then copy the ones that exist
        if os.path.exists(os.path.join(OUT, f)) and not os.path.exists(os.path.join(SRC, f)):
            os.remove(os.path.join(OUT, f))
    for f in iam_extras():
        shutil.copyfile(os.path.join(SRC, f), os.path.join(OUT, f))
    n = 0
    for cloud, svcs in cats.items():
        os.makedirs(os.path.join(OUT, "iam_catalog", cloud), exist_ok=True)
        for s in svcs:
            shutil.copyfile(os.path.join(IAM_CATALOG_SRC, cloud, s + ".json"), os.path.join(OUT, "iam_catalog", cloud, s + ".json"))
            n += 1
    with open(IAM_MANIFEST, "w") as f:
        f.write(iam_manifest(engine, cats))
    print(f"iam: {len(engine)} engine modules + {n} catalogs -> wasm/core/iam_engine, wasm/core/iam_catalog (lazy, not fetched at boot)")


def check_iam():
    """CI: the vendored IAM copies equal core/ byte for byte (nothing written)."""
    engine, cats = iam_files()
    bad = []
    for f in engine:
        p = os.path.join(OUT, "iam_engine", f)
        if not os.path.exists(p) or open(p, "rb").read() != open(os.path.join(IAM_ENGINE_SRC, f), "rb").read():
            bad.append(f"iam_engine/{f}")
    for cloud, svcs in cats.items():
        for s in svcs:
            p = os.path.join(OUT, "iam_catalog", cloud, s + ".json")
            if not os.path.exists(p) or open(p, "rb").read() != open(os.path.join(IAM_CATALOG_SRC, cloud, s + ".json"), "rb").read():
                bad.append(f"iam_catalog/{cloud}/{s}.json")
    for f in iam_extras():
        p = os.path.join(OUT, f)
        if not os.path.exists(p) or open(p, "rb").read() != open(os.path.join(SRC, f), "rb").read():
            bad.append(f)
    if not os.path.exists(IAM_MANIFEST) or open(IAM_MANIFEST).read() != iam_manifest(engine, cats):
        bad.append("iam_engine/manifest.json")
    if bad:
        sys.exit("IAM vendored copies are stale (run python3 wasm/build_cores.py): " + ", ".join(bad[:8]) + (" ..." if len(bad) > 8 else ""))
    print(f"iam: vendored engine + catalogs are current ({len(engine)} modules, {sum(map(len, cats.values()))} catalogs) \u2713")


def main():
    os.makedirs(OUT, exist_ok=True)
    verbatim = _expansion_cores()
    # Make wasm/core an importable package mirror of the repo `core` package, so
    # the vendored modules' `from core.object_store import ...` resolve in Pyodide.
    with open(os.path.join(OUT, "__init__.py"), "w") as f:
        f.write(HEADER)
    for name in CORES:
        with open(os.path.join(SRC, name)) as f:
            src = f.read()
        with open(os.path.join(OUT, name), "w") as f:
            f.write(src if name in verbatim else HEADER + src)
        print(f"core/{name:22} -> wasm/core/{name} ({len(src)} bytes)")
    for name in CORE_PKGS:
        with open(os.path.join(SRC, name)) as f:
            src = f.read()
        os.makedirs(os.path.dirname(os.path.join(OUT, name)), exist_ok=True)
        with open(os.path.join(OUT, name), "w") as f:
            f.write(HEADER + src)
        print(f"core/{name:22} -> wasm/core/{name} ({len(src)} bytes)")
    vendor_iam()
    check_relay_cores()   # fail loudly if a relay loader lags the cores
    check_core_pkgs()
    write_nano_backends()


if __name__ == "__main__":
    if "--check" in sys.argv:          # CI: verify the relay loaders + backend list, write nothing
        check_relay_cores()
        check_core_pkgs()
        check_nano_backends()
        check_iam()
    else:
        main()
