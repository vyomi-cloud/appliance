/* Vyomi Nano — page-side boot loader.
 *
 * Injected into the real console HTML. Responsibilities:
 *   1. Register the service worker and make sure it CONTROLS this page (a SW
 *      doesn't control the page that first registered it until a reload — so
 *      we reload once; thereafter every /api/* fetch is intercepted).
 *   2. Boot Pyodide and load the SAME wasm/ Python backend that passes the
 *      conformance test.
 *   3. Bridge: when the SW posts a (provider, service, op, params) tuple, run
 *      it through the backend and post the JSON result back.
 *   4. Signal "pyodide-ready" so the SW releases any held /api/* requests.
 *
 * The console's own boot() fires its fetches at parse; the SW holds them until
 * step 4, so there's no race — early calls just wait for the backend.
 */
// BASE = the directory this module is served from, so the bundle works both at
// the web root ("/nano-boot.js" -> "") and under a subpath like the portal's
// /nano/ ("/nano/nano-boot.js" -> "/nano"). All asset loads + the SW
// registration below already prefix BASE; the page's fetch shim handles /api.
const BASE = new URL(".", import.meta.url).pathname.replace(/\/$/, "");
// Capture control state SYNCHRONOUSLY (see nano-sw.js for why): the console's
// inline boot() fetches /api/* at parse, before this module runs.
const wasControlledAtStart = !!(navigator.serviceWorker && navigator.serviceWorker.controller);
// Which cloud this console is — drives the live resource census we persist for
// the dashboard's per-cloud footprint pies (null on non-console pages).
// v4 consoles live at /v4/<cloud>/ (the legacy <cloud>-console.html pages are gone for AWS): match both, or no census is ever written
// and Nano's cost_savings / host-distribution stay at zero for v4 users.
const CONSOLE_PROVIDER = (location.pathname.match(/\/(aws|gcp|azure)-console\.html/) || location.pathname.match(/\/v4\/(aws|gcp|azure)(?:\/|$)/) || [])[1] || null;
// The console-next SPA is served at BASE/console-next/ — detect it so bootBackend
// imports the SPA after Pyodide + the SW are ready (slice 1). CONSOLE_PROVIDER
// stays null on this page (its census is provider-scoped, N/A for the SPA shell).
const IS_CONSOLE_NEXT = /\/console-next(\/|$)/.test(location.pathname);

// Persist one key into the shared "nano-spaces" IndexedDB "meta" store (same DB
// the SW reads). Mirrors sw.js's idb() open so it works whether the SW created
// the DB first or not.
function nbMetaPut(k, v) {
  return new Promise((res, rej) => {
    const r = indexedDB.open("nano-spaces", 1);
    r.onupgradeneeded = () => {
      const db = r.result;
      if (!db.objectStoreNames.contains("spaces")) db.createObjectStore("spaces", { keyPath: "space_id" });
      if (!db.objectStoreNames.contains("meta"))   db.createObjectStore("meta",   { keyPath: "k" });
    };
    r.onsuccess = () => {
      try {
        const tx = r.result.transaction("meta", "readwrite");
        tx.objectStore("meta").put({ k, v });
        tx.oncomplete = () => res();
        tx.onerror = () => rej(tx.error);
      } catch (e) { rej(e); }
    };
    r.onerror = () => rej(r.error);
  });
}
// Read one key from the shared "nano-spaces" IndexedDB "meta" store (→ value or null).
function nbMetaGet(k) {
  return new Promise((res) => {
    const r = indexedDB.open("nano-spaces", 1);
    r.onupgradeneeded = () => {
      const db = r.result;
      if (!db.objectStoreNames.contains("spaces")) db.createObjectStore("spaces", { keyPath: "space_id" });
      if (!db.objectStoreNames.contains("meta"))   db.createObjectStore("meta",   { keyPath: "k" });
    };
    r.onsuccess = () => {
      try {
        const g = r.result.transaction("meta", "readonly").objectStore("meta").get(k);
        g.onsuccess = () => res(g.result ? g.result.v : null);
        g.onerror = () => res(null);
      } catch (_) { res(null); }
    };
    r.onerror = () => res(null);
  });
}
const MODULES = [
  "backends/store.py",
  "providers/registry.py", "providers/aws_core_adapter.py",
  "providers/gcp_core_adapter.py", "providers/azure_core_adapter.py",
  "providers/dataplane_adapter.py",   // v2.9.0 — net-new data planes (loaded before aws/azure which import it)
  "providers/aws.py", "providers/gcp.py", "providers/azure.py", "providers/oracle.py",
  "providers/__init__.py",
  // console-next SPA capability manifest (slice 1): the pure manifest builder +
  // its Pyodide adapter. console_next_manifest imports `from core import
  // console_conformance` (vendored under /core, see CORES), NO FastAPI.
  "console_next_manifest.py", "providers/console_next_adapter.py",
  "providers/tf_adapter.py",   // Infrastructure Studio: the Terraform exporter over the in-process native-wire router
  "providers/wire_adapter.py",   // v4 /_wire/* native-wire prefix → AwsWireRouter on the shared registry
];
// The PROVEN conformance cores (vendored into wasm/core/ by build_cores.py).
// aws_core_adapter imports these; they ARE the S3/DynamoDB data-plane.
const CORES = [
  "object_store.py", "s3_object_core.py", "s3_tables_core.py", "s3_insights_core.py", "macie_core.py", "detective_core.py", "auditmanager_core.py", "signer_core.py", "s3_ext_core.py", "s3_vectors_core.py", "imagebuilder_core.py", "reservations_core.py", "networkmanager_core.py", "backup_core.py", "marketplace_core.py", "s3files_core.py", "ec2_metrics_core.py", "observability_core.py", "organizations_core.py", "qr_png.py", "nosql_store.py", "dynamodb_expr.py", "dynamodb_core.py",
  "llm_core.py", "gcp_agentgov_core.py", "bedrock_bda_core.py", "cloudtrail_events_core.py", "iam_events_core.py", "agent_spec_core.py", "agentcore_eval_core.py", "agentcore_ext_core.py", "cedar_wasm_shim.py", "agentcore_command_core.py", "agentcore_gateway_targets.py", "agentcore_runtime_host.py", "gcp_agentengine_core.py", "gcp_agentplatform_core.py", "identity_core.py", "identity_native.py", "waf_core.py", "securityir_core.py", "otel_bridge.py", "xray_admin_core.py", "ai_model_catalog.py", "ai_models_core.py", "bedrock_guardrails_core.py", "bedrock_ctl_core.py", "bedrock_build_core.py", "training_core.py", "import_core.py", "azure_openai_agents_core.py", "bedrock_agents_core.py", "code_sandbox_core.py", "knowledge_core.py", "opensearch_core.py", "redshift_core.py", "zeroetl_core.py", "dms_core.py",
  "backup_vaults_core.py",
  "kms_keystore.py", "kms_core.py", "kv_store.py", "secrets_core.py", "k8s_tier_gate.py",
  "sql_store.py", "mysql_dialect.py", "db_endpoints.py", "rds_core.py", "iam_store.py", "iam_core.py",
  "aws_console_detail.py",   // main-side Nano cores (merged)
  "lease.py", "public_origin.py", "messaging_store.py", "sqs_core.py", "sns_core.py", "elbv2_core.py", "autoscaling_core.py", "gcp_gke_dataplane_core.py", "dlm_core.py", "aws_eks_core.py", "aws_eks_auth.py", "ram_core.py", "dax_core.py",
  "azure_cognitiveservices_core.py",  // Azure AI services engine (Microsoft.CognitiveServices) — loaded before azure_arm_core which delegates to it
  "azure_monitor_core.py",   // Azure Monitor engine (Microsoft.Insights) — loaded before azure_arm_core which delegates to it
  "azure_dns_core.py",   // Azure DNS engine (Microsoft.Network/dnsZones) — loaded before azure_arm_core which delegates to it
  "azure_operationalinsights_core.py",   // Azure Log Analytics engine (Microsoft.OperationalInsights) — loaded before azure_arm_core which delegates to it
  "azure_appconfiguration_core.py",   // Azure App Configuration engine — loaded before azure_arm_core which delegates to it
  "azure_keyvault_certificates_core.py",   // Azure Key Vault certificates (self-signed X.509) — imported by the Azure adapter
  "azure_arm_ext_core.py",   // Azure ARM locks / identity / health / NICs / run commands — loaded before azure_arm_core which delegates to it
  "nano_vm_runtime_core.py",   // Container Apps replicas / guest views / SSM sessions on the in-browser VM (imports its engines lazily)
  "azure_app_core.py",   // Azure Container Apps engine (Microsoft.App) — loaded before azure_arm_core which delegates to it
  "azure_cost_core.py",   // Azure Cost Management + Consumption engine — loaded before azure_arm_core which delegates to it
  "azure_acr_core.py",   // Azure Container Registry engine (registries, repositories, webhooks) — loaded before azure_arm_core which delegates to it
  "azure_webapp_core.py",   // Azure App Service engine (Microsoft.Web: web apps + function apps, plans) — loaded before azure_arm_core which delegates to it
  "azure_eventgrid_core.py",   // Azure Event Grid event subscriptions (Microsoft.EventGrid, topic-scoped) — loaded before azure_arm_core which delegates to it
  "azure_health_core.py",      // Resource health + Advisor (derived from the stored ARM resources)
  "azure_deploy_core.py", "azure_tf_hcl.py", "azure_tf_core.py",   // ARM template deployment engine + azurerm Terraform export/import (lazily imported)
  "azure_templates_core.py",   // Export template engine (ARM→Bicep/Terraform) — lazily imported by azure_arm_core
  "azure_support_core.py",  // Microsoft.Support support requests (imported by azure_arm_core)
  "azure_alerts_core.py",  // Microsoft.AlertsManagement alert evaluation + processing rules (imported by azure_arm_core; needs monitor + operationalinsights first)
  "azure_devsimplified_core.py",    // Dev Simplified Defender insights, Fabric mirror config, Trivy IaC scan hook (imported by azure_arm_core)
  "azure_monitorproducts_core.py",  // Microsoft.Monitor accounts + Microsoft.Dashboard grafana (imported by azure_arm_core)
  "azure_locks_core.py",   // Management locks (Microsoft.Authorization/locks, scoped to ANY resource) — loaded before azure_arm_core which delegates to it
  "k8s_yaml.py",   // YAML reader for Kubernetes manifests — azure_aks_k8s_core imports it
  "azure_aks_k8s_core.py", "kube_state_core.py", "azure_aks_ext_core.py", "azure_promql.py", "azure_webhost_core.py", "azure_autoscale_core.py",   // AKS Kubernetes object store + kubectl (runCommand) — loaded before azure_arm_core
  "vuln_scan_core.py", "secscan_core.py", "ecr_core.py", "malware_scan_core.py", "schedule_core.py",   // image vulnerability scan + security detection engines (azure_security_core imports them)
  "kubescape_catalog.py",   // Kubescape control metadata (generated) — kubescape_core imports it
  "kubescape_core.py",   // Kubescape results + scanner seam (calls the OPA-wasm evaluator) — loaded before azure_arm_core
  "azure_security_core.py", "azure_attackpath_core.py", "azure_security_automations_core.py",   // Microsoft Defender for Cloud (Microsoft.Security) — loaded before azure_arm_core which delegates to it
  "azure_diag_pipeline.py", "azure_arm_data.py", "azure_storage_ext_core.py", "azure_policy_core.py", "azure_policy_builtins.py", "azure_policy_ext_core.py", "azure_defender_ext_core.py", "azure_netsvc_core.py", "azure_pcap_core.py", "azure_workbooks_core.py", "azure_rgtools_core.py", "azure_netcfg_core.py", "azure_webnet_core.py", "azure_webauth_core.py", "azure_aksmon_core.py", "azure_streamanalytics_core.py", "ci_core.py", "azure_acr_tasks_core.py", "azure_entra_tokens_core.py", "azure_apim_expr_core.py", "azure_waf_core.py", "azure_apim_gateway_core.py", "azure_tasks_core.py", "aws_codeconn_core.py", "lambda_cicd_core.py", "k8s_render.py", "azure_flux_core.py", "azure_webdeploy_core.py", "azure_kudu_core.py", "azure_diagnose_core.py", "azure_nm_engine_core.py", "gcp_project.py", "function_shims.py", "gcp_console_tabs.py", "nano_triggers.py", "azure_keyvault_x509_core.py", "azure_arm_core.py", "azure_lb_core.py", "azure_disks_core.py", "azure_compute_disks_vm.py",   // Azure ARM control plane (native /subscriptions/* wire)
  "azure_firewall_eval.py",
  "azure_sentinel_core.py",
  "azure_cfgext_core.py",
  "azure_backup_core.py",
  "azure_sqlbackup_core.py",
  "azure_dpbackup_core.py",
  "azure_files_core.py", "azure_search_sources_core.py", "azure_search_vector_core.py", "azure_search_core.py", "azure_storagemover_core.py", "azure_marketplace_core.py", "azure_billing_ext_core.py",
  // GCP conformance cores — the gcp_core_adapter data-plane (console CRUD).
  "gcp_storageinsights_core.py", "gcp_storage_core.py", "firestore_rules_core.py", "gcp_firestore_core.py", "gcp_datastore_core.py", "gcp_audit_core.py", "gcp_eventarc_core.py", "gcp_apigateway_core.py", "gcp_apigateway_gateway.py", "gcp_hub_core.py", "gcp_kms_import.py", "gcp_kms_core.py",
  "gcp_secretmanager_core.py", "gcp_pubsub_core.py", "gcp_iam_core.py", "gcp_identityplatform_core.py", "gcp_asset_query_core.py", "gcp_wif_core.py", "gcp_trace_core.py", "gcp_apphub_core.py", "gcp_clouddeploy_core.py", "gcp_backupdr_core.py", "gcp_cloudbuild_core.py", "gcp_binauthz_core.py", "gcp_bigquery_core.py", "gcp_osconfig_core.py", "gcp_capacity_core.py", "gcp_commit_core.py", "gcp_servicehealth_core.py", "gcp_dlp_core.py", "gcp_computesim_core.py", "gcp_enrich_core.py", "gcp_hybrid_core.py", "gcp_posture_core.py", "gcp_security_core.py", "gcp_security_enforce.py", "gcp_privateca_core.py", "gcp_cel_core.py", "gcp_cloudsql_core.py", "gcp_artifactregistry_core.py", "gcp_logging_core.py", "gcp_compute_core.py", "instance_catalog.py", "compute_sizes.py", "gcp_compute_instances_core.py", "gcp_compute_ext_core.py", "gcp_resourcemanager_core.py", "gcp_orgpolicy_core.py", "aws_governance_core.py", "verifiedpermissions_core.py", "securitylake_core.py", "fms_core.py", "acm_core.py", "acm_pca_core.py", "shield_core.py", "aws_config_core.py", "aws_config_rules_core.py", "aws_config_packs_core.py", "aws_config_adv_core.py", "aws_config_guard_core.py", "azure_mgmt_groups_core.py", "gcp_pam_core.py", "gcp_run_core.py", "gcp_scc_core.py", "gcp_scc_v1_core.py", "gcp_dns_core.py", "gcp_functions_core.py", "gcp_wire_ext.py", "gcp_ext_specs.py", "gcp_compute_fill_core.py",
  // Azure data-plane cores — the azure_core_adapter data-plane (console CRUD).
  "azure_netaccess.py", "azure_blob_core.py", "azure_cosmos_core.py", "azure_keyvault_secrets_core.py",
  "azure_keyvault_keys_core.py", "azure_purview_core.py", "azure_managedhsm_core.py", "azure_keyvault_certificates_core.py", "azure_queue_core.py", "azure_table_core.py",
  // Generic child/sub-resource store (SQL databases+firewall rules, SB queues) +
  // durable editable settings — azure_core_adapter imports it. Pure stdlib; its
  // state rides az_cosmos's public `nano_sub` attr so nano_persist persists it.
  "azure_subresource_core.py",
  // v2.5.0–2.8.0 net-new service cores — loaded so the console backend is in
  // lock-step with the relay + build_cores (usable now via the Nano relay;
  // dedicated console UI pages are a follow-up). Deps (messaging_store, sql_store,
  // iam_store, lambda_core) are already listed above.
  "gcp_compute_core.py", "gcp_inframanager_core.py",   // main-side Nano cores (merged)
  "azure_graph_ext_core.py", "azure_graph_core.py",
  "azure_cdn_edge_core.py",   // Microsoft Graph (Entra ID: users/groups/apps/service principals/domains/admin units) — own data plane, not ARM-delegated
  "azure_servicebus_core.py", "azure_servicebus_rules.py", "amqp10.py", "azure_servicebus_amqp.py", "eventbridge_core.py", "eventbridge_schemas_core.py", "scheduler_core.py", "lambda_core.py", "lambda_sdk.py",
  "gateway_common.py", "apigateway_gateway.py", "apigateway_core.py", "apigatewayv2_core.py", "event_bus_engine.py", "apigatewayv2_gateway.py", "vpc_core.py", "vpc_vpn_core.py", "vpc_extras_core.py", "mgn_core.py", "vpc_lattice_core.py", "ec2_ops_core.py", "xray_core.py", "netfw_core.py", "dnsfw_core.py", "kinesis_core.py", "cost_model.py", "cloudwatch_core.py", "azure_sql_core.py", "azure_iam_core.py", "logs_core.py", "ssh_access_core.py", "ssm_core.py", "stepfunctions_core.py", "cloudformation_core.py", "gcp_cloudscheduler_core.py", "gcp_container_core.py", "gcp_redis_core.py", "gcp_vertex_core.py", "gcp_iamcredentials_core.py", "gcp_identityplatform_core.py", "gcp_monitoring_core.py", "azure_cmk_core.py", "azure_sql_security_core.py", "azure_storage_svc_core.py", "azure_sql_ext_core.py", "azure_sql_mirror_core.py", "ec2_gap_core.py", "cloudfront_dist_core.py", "rds_gap_core.py", "apigateway_gap_core.py", "ssm_gap_core.py", "glue_catalog_core.py", "ec2_instance_connect_core.py", "dms_gap_core.py",
  "vpc_lattice_dataplane.py",
  "eventbridge_partner_core.py", "ce_core.py", "vpc_encryption_core.py", "savingsplans_core.py", "ec2_ultraservers_core.py", "cloudfront_keys_core.py", "rds_restore_core.py", "appautoscaling_core.py", "cloudformation_stacksets_core.py", "cloudformation_registry_core.py",
  // console-next capability manifest dependency (slice 1): the pure conformance
  // signal module (only imports `os` — safe in Pyodide, no FastAPI).
  "console_conformance.py",
  // Store persistence + shared registry (Fix #1/#2): aws_core_adapter imports
  // nano_registry, so these MUST load. nano_persist serializes the registry →
  // IndexedDB (survives reload) + powers console↔SDK convergence.
  // nano_events (per-resource cloudsim activity log) MUST precede nano_registry,
  // which imports `from core.nano_events import EventStore`.
  "nano_events.py", "nano_registry.py", "nano_persist.py",
  // v4 /_wire/*: the relay's native-wire front door (+ its rds_data dep), imported lazily by wire_adapter.
  "rds_data_core.py", "aws_wire_router.py",
];
// core sub-packages (core/netsim: the shared network engine the VPC / Compute / ARM cores import
// lazily for reachability analysis) — vendored by wasm/build_cores.py CORE_PKGS
const CORE_PKGS = ["tf_export/__init__.py", "tf_export/core.py", "tf_export/hcl.py", "tf_export/graph.py", "tf_export/wire_clients.py", "tf_export/hcl_parse.py", "tf_export/apply.py", "tf_export/aws_apply.py", "tf_export/aws_apply2.py", "tf_export/aws_apigw.py", "tf_export/aws_compute.py", "tf_export/aws_data.py", "tf_export/aws_dynamodb.py", "tf_export/aws_iam.py", "tf_export/aws_kms.py", "tf_export/aws_lambda.py", "tf_export/aws_messaging.py", "tf_export/aws_network.py", "tf_export/aws_ops.py", "tf_export/aws_storage.py", "netsim/__init__.py", "netsim/model.py", "netsim/evaluate.py", "netsim/from_aws.py", "netsim/from_gcp.py", "netsim/from_azure.py", "netsim/flowlogs.py", "netsim/mirror.py", "netsim/enforce.py"];


// Boot screen (wasm/nano-kernel.js): the page paints it first thing in <body>;
// these steps report the real work + timings to it, then close it when ready.
const K = window.__nk || (window.NanoKernel ? window.NanoKernel.start(CONSOLE_PROVIDER ? CONSOLE_PROVIDER.toUpperCase() + " console" : "console") : null)
  || { step: () => ({ ok() {}, fail() {} }), info() {}, carry() {}, ready() {}, fail() {} };

function banner(text, bad) {
  let b = document.getElementById("nano-banner");
  if (!b) {
    b = document.createElement("div");
    b.id = "nano-banner";
    b.style.cssText =
      "position:fixed;left:0;right:0;bottom:0;z-index:99999;pointer-events:none;font:12px/1.4 ui-monospace,Menlo,monospace;" +
      "padding:6px 12px;text-align:center;color:#fff;background:" + (bad ? "#b91c1c" : "#065f46");
    document.body.appendChild(b);
  }
  b.style.background = bad ? "#b91c1c" : "#065f46";
  b.textContent = text;
}

async function bootBackend() {
  banner("Nano: booting Pyodide (in-browser cloud backend)…");
  let st = K.step("kernel", "loading Pyodide 0.26.2: CPython on WebAssembly");
  // Same-origin runtime first (wasm/fetch_pyodide.py vendors it) — a CDN stall would leave Nano
  // stuck here; the public CDN stays as the fallback when the bundle doesn't carry it.
  const PYODIDE_CDN = "https://cdn.jsdelivr.net/pyodide/v0.26.2/full/";
  const PYODIDE_LOCAL = new URL(BASE + "/vendor/pyodide/", location.origin).href;
  // pyodide-source.json (tracked; wasm/fetch_pyodide.py flips it to {"local": true}) says whether this
  // bundle carries the runtime, so a bundle without it never fires a request that is expected to 404.
  const pyodideBase = await fetch(BASE + "/pyodide-source.json", { cache: "no-store" })
    .then((r) => r.json()).then((j) => (j && j.local ? PYODIDE_LOCAL : PYODIDE_CDN), () => PYODIDE_CDN);
  const { loadPyodide } = await import(pyodideBase + "pyodide.mjs");
  const py = await loadPyodide({ indexURL: pyodideBase });
  try { await py.loadPackage("tzdata"); } catch (_) {}   // zoneinfo database (Cloud Scheduler / Monitoring time zones)
  let pyv = ""; try { pyv = py.runPython("import sys; sys.version.split()[0]"); } catch (_) {}
  st.ok("Python " + (pyv || "3") + " · Pyodide " + (py.version || "0.26.2"));
  // sqlite3 is a separate Pyodide package (vendored by wasm/fetch_pyodide.py): the SQL data
  // planes (Azure SQL query editor, RDS Data API) need it — the relay worker loads it too.
  try { await py.loadPackage("sqlite3"); } catch (e) { console.warn("[nano] sqlite3 load skipped:", e); }
  // `cryptography` (Pyodide 0.26.2 ships 42.0.5 + cffi + openssl, ~7 MB) makes AWS Signer sign with a REAL ECDSA P-384/P-256 or RSA-2048 key pair instead of the
  // labelled HMAC stand-in, and lets the cores that probe for it (ACM, Private CA, KMS, ...) use real X.509 / keys. It must be loaded BEFORE the cores import:
  // signer_core decides HAVE_CRYPTO at import time. If it fails to load the cores fall back (Signer: HMAC stand-in, stated in every response).
  try { await py.loadPackage("cryptography"); } catch (e) { console.warn("[nano] cryptography load skipped (Signer falls back to the HMAC stand-in):", e); }
  // Knowledge Bases parse PDFs with pure-Python pypdf (BSD-3), which is NOT in the Pyodide 0.26 package set: unpack the vendored wheel
  // (wasm/pylib/, ~0.4 MB, same-origin, no PyPI call). Without it a .pdf fails ingestion with an explicit reason (DOCX/XLSX/PPTX need nothing).
  try { py.unpackArchive(await (await fetch(BASE + "/pylib/pypdf-7.1.0-py3-none-any.whl")).arrayBuffer(), "wheel"); } catch (e) { console.warn("[nano] pypdf unavailable (PDF knowledge-base documents will fail):", e); }
  // Infrastructure Studio's Terraform exporter reads AWS state through botocore's serializers/parsers (pure Python, trimmed to 8 service models, wasm/build_botocore_lite.py) + jmespath.
  try { await py.loadPackage(["python-dateutil", "urllib3"]); for (const w of ["botocore-lite.whl", "jmespath-1.0.1-py3-none-any.whl"]) py.unpackArchive(await (await fetch(BASE + "/pylib/" + w)).arrayBuffer(), "wheel"); }
  catch (e) { console.warn("[nano] Terraform exporter unavailable:", e); }
  // Cedar policy engine (AgentCore gateway ENFORCE policies): the OSS Cedar core as WebAssembly, vendored in wasm/cedar/ (4.4 MB).
  try { const { installCedar } = await import(BASE + "/cedar/cedar-eval.mjs"); await installCedar(new URL(BASE + "/cedar/", location.origin).href); }
  catch (e) { console.warn("[nano] Cedar evaluator unavailable (ENFORCE gateways fail closed):", e); }
  // Kubernetes posture for Defender for Cloud: the regolibrary (Kubescape) Rego controls compiled to
  // WebAssembly with OPA (wasm/kubescape/). kubescape_core calls globalThis.__vyomi_kubescape_eval
  // synchronously; if this fails to load, Defender reports the scanner as unavailable (never fakes).
  try {
    const { installKubescape } = await import(BASE + "/kubescape/ks-eval.mjs");
    await installKubescape(new URL(BASE + "/kubescape/", location.origin).href);
  } catch (e) { console.warn("[nano] Kubescape evaluator unavailable:", e); }
  // RDS StartExportTask writes real Parquet: vendored parquet-wasm + apache-arrow
  // (wasm/parquet/), lazy-loaded on the first export (this only installs the bridge).
  try {
    const { installParquet } = await import(BASE + "/parquet/parquet-loader.js");
    installParquet(new URL(BASE + "/parquet/", location.origin).href);
  } catch (e) { console.warn("[nano] Parquet bridge unavailable (RDS exports will fail):", e); }
  st = K.step("fs", "mounting /wasm: " + MODULES.length + " console modules");
  py.FS.mkdir("/wasm"); py.FS.mkdir("/wasm/backends"); py.FS.mkdir("/wasm/providers");
  py.FS.writeFile("/wasm/__init__.py", "");
  py.FS.writeFile("/wasm/backends/__init__.py", "");
  for (const m of MODULES) {
    const src = await (await fetch(BASE + "/" + m)).text();
    py.FS.writeFile("/wasm/" + m, src);
  }
  // The vendored cores live under /core (their own `core` package) so their
  // `from core.object_store import ...` imports resolve, exactly as in the repo.
  st.ok();
  st = K.step("fs", "mounting /core: " + CORES.length + " cloud engines (AWS · GCP · Azure)");
  py.FS.mkdir("/core"); py.FS.writeFile("/core/__init__.py", "");
  for (const c of CORES)
    py.FS.writeFile("/core/" + c, await (await fetch(BASE + "/core/" + c)).text());
  for (const c of CORE_PKGS) {
    try { py.FS.mkdir("/core/" + c.split("/")[0]); } catch (e) { /* exists */ }
    py.FS.writeFile("/core/" + c, await (await fetch(BASE + "/core/" + c)).text());
  }
  st.ok();
  // RDS + Cloud SQL Postgres run on REAL Postgres (PGlite) in the page too, so host apps (psql/psycopg/JDBC) reach them through the
  // mesh/tunnel (pglite-loader publishes each database on a host port). MySQL-family instances keep the sqlite store behind the
  // dialect translator (no MySQL WebAssembly build). Must run BEFORE the kernel step below: the first nano_registry.get() builds the
  // RDS/Cloud SQL stores with the right engine, and every adapter caches them at import (a later swap left the console on a dead store).
  try {
    const pgOk = await Promise.race([import("./pglite-loader.js").then((m) => m.installPGlite()), new Promise((r) => setTimeout(() => r(false), 12000))]);
    if (pgOk) py.runPython("import sys; sys.path.insert(0, '/')\nfrom core import nano_registry as _r\n_r.USE_PGLITE = True");
    else console.warn("[nano] PGlite unavailable: RDS/Cloud SQL keep the sqlite engine");
  } catch (e) { console.warn("[nano] PGlite skipped:", e); }
  st = K.step("kernel", "importing the engines and wiring the console router");
  py.runPython(`
import sys; sys.path.insert(0, "/")
from wasm.backends.store import Backends
from wasm import providers as P
from wasm.providers import console_next_adapter as _CN
import json
_B = Backends()
def _disp(payload_json):
    # ONE JSON-string arg (parsed here), so params with booleans/null/nested
    # objects survive — embedding JSON.stringify(params) as Python source would
    # turn true/false/null into NameErrors. (Same pattern as relay/nano-endpoint.)
    d = json.loads(payload_json)
    from core import nano_vm_runtime_core as _nvr
    try:
        out = _disp0(d)
    except _nvr.NeedVm:       # a hook needs the in-browser VM: the page runs the queued scripts and replays this request
        return json.dumps({"__need_vm": True})
    post = _nvr.take_post()   # fire-and-forget scripts (launch/stop a replica process), run by the page after the response
    if post:
        o = json.loads(out)
        if isinstance(o, dict):
            o["__vm_post"] = post
            out = json.dumps(o)
    return out
def _disp0(d):
    prov = d["provider"]
    # console-next SPA (slice 1): the "_console" pseudo-provider is NOT a cloud in
    # the registry — it serves /api/console/* (capabilities now; facade data plane
    # is slice 2). Route it straight to the console_next adapter.
    if prov == "_console":
        return json.dumps(_CN.handle(d["op"], d.get("params") or {}))
    if prov == "_wire":   # v4 consoles: native wire via the relay's AwsWireRouter (same stores)
        from wasm.providers import wire_adapter as _W
        return json.dumps(_W.handle(d.get("params") or {}))
    if d.get("service") == "_tf":     # Infrastructure Studio: Terraform export graph/bundle/classify + import plan/apply/destroy
        from wasm.providers import tf_adapter as _T
        return json.dumps(_T.handle(d["op"], d.get("params") or {}))
    return json.dumps(P.dispatch(_B, prov, d["service"], d["op"],
                                 params=d.get("params") or {}))
async def _adisp(payload_json):
    # The native wire on the ASYNC router path (AwsWireRouter.ahandle): RDS snapshots
    # read the engine and StartExportTask awaits the browser's Parquet writer.
    d = json.loads(payload_json)
    if d["provider"] == "_wire":
        from wasm.providers import wire_adapter as _W
        return json.dumps(await _W.ahandle(d.get("params") or {}))
    return _disp(payload_json)
import builtins; builtins._disp = _disp; builtins._adisp = _adisp
# In-browser VM runtime for Container Apps / Azure VM guest views / SSM sessions (core/nano_vm_runtime_core.py).
try:
    import js
    from core import nano_vm_runtime_core as _nvr
    def _nvr_host():
        nv = getattr(js.globalThis, "NanoVM", None)
        return json.loads(str(nv.hostVm())) if nv is not None else None
    def _nvr_running(cloud):
        nv = getattr(js.globalThis, "NanoVM", None)
        return json.loads(str(nv.runningOf(cloud))) if nv is not None else []
    _nvr.attach(_nvr_host, _nvr_running)
    builtins._nvr = _nvr
except Exception as _e:
    print("[nano] VM runtime not attached:", _e)
# Managed Kubernetes (AKS/GKE/EKS) is Pro/Max/Enterprise only (core/k8s_tier_gate.py). Armed BEFORE any request is
# served and FAILING CLOSED (Free) until the licence tier arrives from the service worker below.
from core import k8s_tier_gate as _k8sg
_k8sg.arm_nano()
`);
  const syncK8sTier = async () => {
    try {
      // CI bypass (runners only; localhost): localStorage.vyomi_ci_tier, set by the Playwright init script.
      const ci = (location.hostname === "localhost" || location.hostname === "127.0.0.1") ? localStorage.getItem("vyomi_ci_tier") : null;
      if (ci) { py.runPython(`from core import k8s_tier_gate as _g; _g.set_tier(${JSON.stringify(ci)}, "")`); return; }
      const t = await (await fetch(BASE + "/api/runtime/tier", { cache: "no-store" })).json();
      py.runPython(`from core import k8s_tier_gate as _g; _g.set_tier(${JSON.stringify(String(t.active_tier || "free"))}, ${JSON.stringify(String(t.primary_cloud || ""))})`);
    } catch (_) { /* unknown tier -> stays Free (locked) */ }
  };
  await syncK8sTier();
  setInterval(syncK8sTier, 30000);
  globalThis.vyomiSyncK8sTier = syncK8sTier;      // called after (de)activation so the gate follows the licence at once
  st.ok();
  // ── Local-LLM bridge (WebLLM) ───────────────────────────────────────
  // Bedrock / Vertex AI / Azure OpenAI answer from core/llm_core. On Nano the only possible model is one the BROWSER runs, so
  // a page that has one registers it here: vyomiRegisterLLM({model, chat(reqJson) -> Promise<json string>}) or, when the browser
  // has WebGPU, vyomiEnableWebLLM() loads @mlc-ai/web-llm and registers a small instruct model. With neither, llm_core reports
  // no backend and every model call returns the honest ModelNotReady error (never a canned answer).
  py.runPython(`
import json, builtins
async def _llm_bridge_chat(msgs, system, max_tokens, temperature, stop):
    import js
    eng = getattr(js.globalThis, "__vyomiLlm", None)
    if eng is None:
        raise RuntimeError("no in-browser model is registered")
    r = await eng.chat(json.dumps({"messages": msgs, "max_tokens": max_tokens, "temperature": temperature, "stop": stop}))
    return json.loads(str(r))
def _llm_bridge_set(model):
    from core import llm_core
    llm_core.set_async_backend(_llm_bridge_chat if model else None, model=model or None)
def _llm_bridge_status():
    from core import llm_core
    return json.dumps(llm_core.status(probe=False))
builtins._llm_bridge_set = _llm_bridge_set; builtins._llm_bridge_status = _llm_bridge_status
`);
  globalThis.vyomiRegisterLLM = (engine) => {
    globalThis.__vyomiLlm = engine || null;
    py.runPython(`_llm_bridge_set(${JSON.stringify(engine ? String(engine.model || "webllm") : "")})`);
  };
  // ── In-browser embeddings (transformers.js + ONNX all-MiniLM-L6-v2, ~23 MB q8, 384-d, WASM: no WebGPU needed) ──────────
  // Backs Bedrock Knowledge Bases (Titan/Cohere/nomic embed ids resolve to it). Loaded lazily on the first embed call; if the
  // model cannot be fetched (offline/blocked) llm_core falls back to its labelled deterministic "vyomi-hash-embed".
  py.runPython(`
import json, builtins
async def _embed_bridge(texts):
    import js
    r = await js.globalThis.vyomiEmbed(json.dumps(texts))
    return json.loads(str(r))
def _embed_bridge_set(model):
    from core import llm_core
    llm_core.set_async_embed(_embed_bridge if model else None, model=model or None)
builtins._embed_bridge_set = _embed_bridge_set
`);
  let __embPipe = null;
  globalThis.vyomiEmbed = async (textsJson) => {
    if (!__embPipe) {
      __embPipe = (async () => {
        const tf = globalThis.transformers || await import("https://cdn.jsdelivr.net/npm/@xenova/transformers@2.17.2");
        return tf.pipeline("feature-extraction", "Xenova/all-MiniLM-L6-v2", { quantized: true });
      })();
      __embPipe.catch(() => { __embPipe = null; });
    }
    const pipe = await __embPipe;
    const out = await pipe(JSON.parse(textsJson), { pooling: "mean", normalize: true });
    return JSON.stringify(out.tolist());
  };
  py.runPython(`_embed_bridge_set("all-minilm-l6-v2")`);
  globalThis.vyomiLlmStatus = () => JSON.parse(py.runPython("_llm_bridge_status()"));
  // The four web LLMs the Nano catalogue lists (core/ai_model_catalog.py, web mode). id = catalogue id, mlc = WebLLM model_id.
  globalThis.vyomiWebLLMModels = [
    { id: "smollm2-360m", name: "SmolLM2 360M", mlc: "SmolLM2-360M-Instruct-q4f16_1-MLC", size: "~0.3 GB" },
    { id: "qwen2.5-0.5b", name: "Qwen2.5 0.5B", mlc: "Qwen2.5-0.5B-Instruct-q4f16_1-MLC", size: "~0.4 GB" },
    { id: "llama3.2-1b", name: "Llama 3.2 1B", mlc: "Llama-3.2-1B-Instruct-q4f16_1-MLC", size: "~0.7 GB" },
    { id: "qwen2.5-1.5b", name: "Qwen2.5 1.5B", mlc: "Qwen2.5-1.5B-Instruct-q4f16_1-MLC", size: "~1 GB" },
  ];
  let __webllmEngine = null;
  globalThis.vyomiEnableWebLLM = async (modelId, onProgress) => {
    const known = globalThis.vyomiWebLLMModels.find((m) => m.id === modelId || m.mlc === modelId);
    if (known) modelId = known.mlc;
    if (!("gpu" in navigator)) throw new Error("WebGPU is not available in this browser, so WebLLM cannot run here.");
    const webllm = globalThis.webllm || await import("https://cdn.jsdelivr.net/npm/@mlc-ai/web-llm@0.2.79/+esm");
    const list = (webllm.prebuiltAppConfig && webllm.prebuiltAppConfig.model_list) || [];
    const id = modelId || (list.find((m) => /SmolLM2-360M-Instruct/i.test(m.model_id)) || list.find((m) => /Qwen2\.5-0\.5B-Instruct/i.test(m.model_id)) || {}).model_id;
    if (!id) throw new Error("No small WebLLM model is listed by this WebLLM build.");
    if (__webllmEngine) { try { await __webllmEngine.unload(); } catch (_) {} __webllmEngine = null; }   // one model resident at a time
    const engine = await webllm.CreateMLCEngine(id, { initProgressCallback: (p) => onProgress && onProgress(p) });
    __webllmEngine = engine;
    vyomiRegisterLLM({
      model: (globalThis.vyomiWebLLMModels.find((m) => m.mlc === id) || {}).id || id,
      chat: async (reqJson) => {
        const q = JSON.parse(reqJson);
        globalThis.__vyomiLongJobs = (globalThis.__vyomiLongJobs || 0) + 1;   // a hosted agent makes several model calls inside ONE request: keep the SW's 15 s window open
        let r;
        try { r = await engine.chat.completions.create({ messages: q.messages, max_tokens: q.max_tokens, temperature: q.temperature, ...(q.stop ? { stop: q.stop } : {}), stream: false }); }
        finally { globalThis.__vyomiLongJobs--; }
        const c = r.choices[0];
        return JSON.stringify({ text: c.message.content || "", input_tokens: r.usage && r.usage.prompt_tokens, output_tokens: r.usage && r.usage.completion_tokens, finish_reason: c.finish_reason === "length" ? "length" : "stop" });
      },
    });
    return id;
  };

  // ── Live engine status (Dashboard > Service status) ─────────────────
  // This runtime checks every registry store (built + state reads back) and
  // records the result; the SW's /api/runtime/readiness builds the cards from
  // the fresh reports, so a card is "ready" only when an engine really is.
  async function writeEngines() {
    const key = "engines:" + (CONSOLE_PROVIDER || "page");
    try {
      const stores = JSON.parse(py.runPython("import json\nfrom core import nano_persist as _np\njson.dumps(_np.health_registry())"));
      await nbMetaPut(key, { ts: Date.now(), stores });
    } catch (e) {
      try { await nbMetaPut(key, { ts: Date.now(), error: String(e && e.message || e).slice(0, 200) }); } catch (_) {}
    }
  }
  writeEngines(); setInterval(writeEngines, 30000);

  // CPU: time this engine spends running Python (every request, census, health check
  // goes through runPython), reported with the census as busy ms per window.
  let _busyMs = 0, _busySince = performance.now();
  { const _rp = py.runPython.bind(py);
    py.runPython = (...a) => { const t = performance.now(); try { return _rp(...a); } finally { _busyMs += performance.now() - t; } }; }
  const takeBusy = () => { const now = performance.now(), r = { busy_ms: Math.round(_busyMs), window_ms: Math.round(now - _busySince) };
    _busyMs = 0; _busySince = now; return r; };

  const dispatch = (prov, svc, op, params) =>
    JSON.parse(py.runPython(
      `_disp(${JSON.stringify(JSON.stringify({ provider: prov, service: svc, op, params: params || {} }))})`));
  // `_wire` (v4 native-wire consoles) runs on the async router so awaiting engines
  // (PGlite snapshots, the Parquet writer for RDS exports) work from the console too.
  // Faithful IAM (off by default; zero Python calls while the space's enforcement document is off): see nano-iam-hook.js.
  let _iam = null;
  import("./nano-iam-hook.js").then((m) => { _iam = { hook: m.createIamHook({ py, base: BASE }), guardWire: m.guardWire }; globalThis.NanoIamHook = _iam.hook; }).catch(() => {});
  const armGuarded = async (method, params) => {
    const { headers, body_b64, ...rest } = params;
    const d = _iam && await _iam.guardWire(_iam.hook, { method, path: rest.path, query: rest.query, headers, body_b64 });
    if (d) { let b = null; try { b = JSON.parse(atob(d.body_b64)); } catch (_) {} return { __http: { status: d.status, headers: d.headers, body: b } }; }
    return dispatch("azure", "_arm", method, rest);
  };
  const adispatch0 = async (prov, svc, op, params) => prov === "_iam"        // /api/iam/* (sw.js): the faithful-IAM API, same routes as Mesh
    ? (_iam ? _iam.hook.api(op, params.path, params.query, params.body) : { status: 503, body: { error: "IAM hook not ready" } })
    : prov === "azure" && svc === "_arm" && params && params.headers ? await armGuarded(op, params)      // ARM via /_wire/subscriptions: credentials ride along, so the IAM gate can run
    : prov !== "_wire" ? dispatch(prov, svc, op, params)
    : (_iam && await _iam.guardWire(_iam.hook, params || {})) || JSON.parse(await py.runPythonAsync(
      `await _adisp(${JSON.stringify(JSON.stringify({ provider: prov, service: svc, op, params: params || {} }))})`));
  // VM-backed data planes (Container Apps replicas, job executions, SSM targets): the Python engine asks for scripts to run
  // in the in-browser VM (it cannot await the VM mid-request), the page runs them and replays the SAME request; scripts the
  // engine queued for after the response (launch / stop a replica process) run once it has answered.
  const vmScripts = (list) => Promise.all((list || []).map((r) => window.NanoVM.runScript(r.vm, r.script, r.timeout_ms)));
  const adispatch = async (prov, svc, op, params) => {
    if (prov === "_wire" || !window.NanoVM || !window.NanoVM.enabled()) return adispatch0(prov, svc, op, params);
    try { py.runPython("_nvr.begin()"); } catch (_) { return adispatch0(prov, svc, op, params); }   // runtime not attached
    let out = null;
    for (let i = 0; i < 16; i++) {
      out = await adispatch0(prov, svc, op, params);
      if (!out || !out.__need_vm) break;
      const need = JSON.parse(py.runPython("import json as _j; _j.dumps(_nvr.take_need())"));
      const res = await vmScripts(need);
      need.forEach((r, k) => py.runPython(`_nvr.set_result(${JSON.stringify(r.key)}, ${JSON.stringify(JSON.stringify(res[k]))})`));
    }
    if (out && out.__need_vm) return { ok: false, error: "The in-browser VM did not answer in time." };
    if (out && out.__vm_post) { const post = out.__vm_post; delete out.__vm_post; await vmScripts(post); }
    return out;
  };

  // ── Live resource census ──────────────────────────────────────────
  // The dashboard page has no Pyodide, so it can't see the resources THIS
  // page's backend holds. We count them here (registry._census_dispatch) and
  // persist to IndexedDB; the SW's /api/runtime/host-distribution reads the
  // fresh censuses to draw REAL per-cloud footprint pies. Includes the actual
  // WASM linear-memory size — a genuine live runtime-utilization number.
  const heapBytes = () => {
    try { return (py._module && py._module.HEAP8 && py._module.HEAP8.byteLength) || 0; }
    catch (_) { return 0; }
  };
  async function writeCensus() {
    if (!CONSOLE_PROVIDER) return;
    try {
      const c = dispatch(CONSOLE_PROVIDER, "_census", "GET", {});
      c.wasm_heap_bytes = heapBytes();
      Object.assign(c, takeBusy());
      c.ts = Date.now();
      await nbMetaPut("census:" + CONSOLE_PROVIDER, c);
    } catch (_) { /* best-effort — never disturb the console */ }
  }
  let _censusTimer = null;
  const scheduleCensus = () => {
    if (_censusTimer) return;
    _censusTimer = setTimeout(() => { _censusTimer = null; writeCensus(); }, 400);
  };

  // ── Store persistence + cross-context sync (Fix #1 persistence / #2 parity) ──
  // The shared registry is snapshotted to IndexedDB after each mutation and
  // rehydrated on boot (survives logout/login), and a BroadcastChannel tells the
  // other context (console ↔ relay page) to reload so an SDK/console create shows
  // up on the other side. All guarded — persistence NEVER blocks the console.
  const STORE_KEY = "nano:stores";
  let _bc = null; try { _bc = new BroadcastChannel("nano-stores"); } catch (_) {}
  let _restoring = false, _storeTimer = null;
  // The state this context last saved or restored. Only a change from it is published, so a
  // read never writes back a snapshot that may be older than the other context's latest change
  // (which would undo it — e.g. a CLI verify overwritten by the console's stale copy).
  let _lastStores = null;
  function captureStores() {
    try { return py.runPython("import json; from core import nano_persist; json.dumps(nano_persist.capture_registry())"); }
    catch (_) { return null; }
  }
  function restoreStores(blobJson) {
    if (!blobJson) return;
    try {
      py.globals.set("_vy_blob", blobJson);
      py.runPython("import json; from core import nano_persist; nano_persist.restore_registry(json.loads(_vy_blob))");
      _lastStores = captureStores();
    } catch (_) {}
  }
  // A restore reads the snapshot (async) and applies it later. If a save marked keys as synced in
  // between, the stale blob would look like "someone deleted those keys" and drop a resource that
  // was created a moment ago (an AKS cluster PUT → 200, then GET → 404 while the console polled).
  // So a blob read before a save started is discarded.
  let _saveGen = 0;
  async function restoreShared() {
    const g = _saveGen;
    const blob = await nbMetaGet(STORE_KEY);
    if (g === _saveGen) restoreStores(blob);
  }
  async function writeStores(notify) {
    try {
      const j = captureStores(); if (!j || j === _lastStores) return;   // unchanged: nothing to publish
      _lastStores = j; _saveGen++;
      py.runPython("from core import nano_persist; nano_persist.mark_saved_registry()");
      await nbMetaPut(STORE_KEY, j);
      if (notify && _bc) { try { _bc.postMessage({ k: STORE_KEY, t: Date.now() }); } catch (_) {} }
    } catch (_) { /* best-effort */ }
  }
  // Reads batch their (no-op) saves on a 400 ms debounce; a WRITE saves on the next tick, so a
  // reload / tab close right after creating something no longer drops it (the 400 ms window
  // used to lose writes made just before a reload).
  const scheduleStoresSave = (write) => {
    if (_storeTimer && !write) return;
    if (_storeTimer) clearTimeout(_storeTimer);
    _storeTimer = setTimeout(() => { _storeTimer = null; writeStores(true); }, write ? 0 : 400);
  };
  const isWrite = (tuple) => tuple[0] === "_wire"
    ? !["GET", "HEAD", "OPTIONS"].includes(String(tuple[2]).toUpperCase())
    : !/^(get|list|describe|head|query|search|read)/i.test(String(tuple[2] || ""));
  if (_bc) _bc.onmessage = async (e) => {
    if (!e.data || e.data.k !== STORE_KEY || _restoring) return;
    _restoring = true;
    try { await restoreShared(); } finally { _restoring = false; }
  };
  // Boot: rehydrate the persisted dataset into the shared registry BEFORE releasing
  // /api/* requests, so the console opens with its previous resources intact.
  st = K.step("store", "restoring your resources from IndexedDB");
  try { restoreStores(await nbMetaGet(STORE_KEY)); st.ok(); } catch (e) { st.ok("starting fresh"); }

  // AWS Systems Manager Session Manager (console endpoints /api/ssm/sessions*): sessions live in the shared ssh_access store
  // (Python); a session's commands run in the target EC2 instance's in-browser VM through the VM host's exec.
  const ssmSession = async (op, params) => {
    const body = params.body || {};
    const hostErr = (status, detail) => ({ __http: { status, body: { detail }, headers: {} } });
    const ssm = (o, b) => JSON.parse(py.runPython(`_nvr.ssm_op(${JSON.stringify(o)}, ${JSON.stringify(JSON.stringify(b))})`));
    if (op === "SsmStart") {
      const r = ssm("Start", body);
      return r.ok ? r : { __http: { status: r.status || 400, body: { __type: r.code, message: r.message + (r.code === "TargetNotConnected"
        ? " In Nano an instance is a managed node only while its in-browser VM is running (turn on in-browser VMs, then launch it)." : "") }, headers: {} } };
    }
    if (op === "SsmList") return ssm("List", body);
    if (op === "SsmTerminate") { const r = ssm("Terminate", { session_id: params.ref }); return r.ok ? r : hostErr(r.status || 400, r.message || r.code); }
    const t = ssm("Target", { session_id: params.ref });          // SsmExec
    if (!t.ok) return hostErr(t.status || 404, t.detail || "SessionNotFound");
    const r = await window.NanoVM.handle("aws", "Exec", { ref: t.target, body: { command: String(body.command || "") } });
    return r && r.__http ? r : { session_id: params.ref, ...r };
  };

  // Bridge: SW -> page dispatch -> SW
  navigator.serviceWorker.addEventListener("message", async (ev) => {
    // A restarted service worker has forgotten who is ready; this page still is.
    if (ev.data && ev.data.type === "vyomi-ready-ping") { ev.source && ev.source.postMessage({ type: "pyodide-ready" }); return; }
    if (!ev.data || ev.data.type !== "vyomi-dispatch") return;
    const port = ev.ports[0];
    // wllama (imported chat models) may download/load a base GGUF or generate for longer than the SW's 15 s window: tell the SW we are alive.
    const ka = setInterval(() => { try { const w = globalThis.vyomiWllama && globalThis.vyomiWllama.status(); if ((w && (w.busy || w.phase === "downloading" || w.phase === "loading")) || globalThis.__vyomiLongJobs > 0) port.postMessage({ keepalive: true }); } catch (_) {} }, 4000);
    try {
      // Rehydrate from the SHARED snapshot before serving, so this op sees resources
      // created in the OTHER context (the SDK/relay worker) even if a boot-time
      // restore or a BroadcastChannel notification was missed — this is what makes
      // console<->CLI reads consistent regardless of timing. Guarded: skip when a
      // save is pending (_storeTimer) so we never clobber a just-created local
      // resource before it has been flushed to the shared snapshot — the stale
      // snapshot's shallow dict-merge would otherwise REPLACE a parent record
      // (e.g. a Cloud SQL instance) and drop a sub-resource just added to it
      // (a database) before the debounced save landed.
      // A pending debounced save means a READ-classified op (e.g. an S3 Access Grants GetDataAccess GET,
      // which mints credentials) changed local state that the snapshot does not hold yet: flush it first,
      // otherwise the restore below would overwrite it with the stale snapshot and lose it.
      if (_storeTimer && !_restoring) { clearTimeout(_storeTimer); _storeTimer = null; await writeStores(true); }
      if (!_restoring) {
        _restoring = true;
        try { await restoreShared(); } catch (_) {} finally { _restoring = false; }
      }
      const [prov, svc, op, params] = ev.data.tuple;
      // In-browser VM compute (wasm/vm): connect-info / key / exec are answered by
      // the VM host; any other mutating op may have created/stopped/deleted an
      // instance, so the host reconciles its VMs against the stores right after.
      const out = svc === "_vm"
        ? (window.NanoVM ? await (/^Ssm/.test(op) ? ssmSession(op, params || {}) : window.NanoVM.handle(prov, op, params || {}))
                         : { __http: { status: 409, body: { detail: { error: "NoRuntime", hint: "In-browser VM compute is not loaded in this view." } } } })
        : await adispatch(prov, svc, op, params || {});
      if (window.NanoVM && svc !== "_vm" && !/^(GET|HEAD|List|Get|Describe|Query|Scan)/.test(op)) window.NanoVM.kick();
      scheduleCensus();       // any op may have mutated state — refresh the footprint
      // Persist + notify the other contexts BEFORE answering a write: when the console sees the
      // response, the change is already in the shared snapshot, so a CLI call right after reads it.
      if (isWrite(ev.data.tuple)) await writeStores(true); else scheduleStoresSave(false);
      port.postMessage(out);
    } catch (e) {
      // Unhandled engine exception in the in-browser backend: report it (scrubbed) —
      // the same failure class the appliance middleware reports as a 5xx.
      try {
        const t = (ev.data.tuple || []);
        window.VyomiIssueReporter && window.VyomiIssueReporter.send({
          kind: "exception", cloud: t[0], service: t[1], action: String(t[2] || "dispatch"),
          status: 500, message: String(e && e.message || e), stack: String(e && e.stack || e) });
      } catch (_) {}
      port.postMessage({ ok: false, error: String(e) });
    } finally { clearInterval(ka); }
  });

  // In-browser VM compute: the host is ~15 KB and inert unless the nano_vm_compute
  // flag is on; the engine + image load inside the VM workers on first launch only.
  await new Promise((res) => {
    const sc = document.createElement("script");
    sc.src = BASE + "/vm/nano-vm-host.js"; sc.onload = res; sc.onerror = res;
    document.head.appendChild(sc);
  });
  if (window.NanoVM) window.NanoVM.setPyHooks({
    guestCommand: (kind, body) => String(py.runPython(`_nvr.guest_command(${JSON.stringify(kind)}, ${JSON.stringify(body)})`)),
    guestParse: (kind, out) => String(py.runPython(`_nvr.guest_parse(${JSON.stringify(kind)}, ${JSON.stringify(out)})`)),
  });
  if (window.NanoVM) window.NanoVM.init({
    listDesired: async () => {
      if (!_restoring && !_storeTimer) {
        _restoring = true;
        try { await restoreShared(); } catch (_) {} finally { _restoring = false; }
      }
      const r = dispatch("aws", "_vms", "List", {});
      return r && r.ok ? r.items : null;
    },
    annotate: (cloud, ref, runtime) => { try { dispatch(cloud, "_vms", "Annotate", { cloud, ref, runtime }); scheduleStoresSave(); } catch (_) {} },
    terminate: (cloud, ref) => { try { const r = dispatch(cloud, "_vms", "Terminate", { cloud, ref }); scheduleStoresSave(); return r; } catch (_) { return null; } },
  });

  writeCensus();                              // initial (heap + any seeded state)
  setInterval(writeCensus, 5000);             // heartbeat: keeps the census "fresh"
  addEventListener("pagehide", writeCensus);  // best-effort final snapshot

  // Release any held /api/* requests.
  const reg = await navigator.serviceWorker.ready;
  (reg.active || navigator.serviceWorker.controller).postMessage({ type: "pyodide-ready" });
  K.ready((CONSOLE_PROVIDER ? CONSOLE_PROVIDER.toUpperCase() + " console" : "console") + " ready: running entirely in your browser");
  // Public readiness signal (tests, embedding pages): the in-browser backend now answers.
  // Host access to in-browser databases: psql / mysql / ORMs reach RDS + Cloud SQL instances through `vyomi-tunnel` (db-bridge.js).
  // API Gateway data plane: backend calls leave the tab through the local tunnel / hosted relay (core/gcp_apigateway_gateway.ahandle).
  try { import("./gw-bridge.js").then((m) => m.installGatewayBridge()).catch((e) => console.warn("[nano] gateway bridge skipped:", e)); } catch (_) {}
  // Real head training behind Bedrock/Vertex/Azure model customization (core/training_core.py): in-tab MiniLM embeddings + a typed-array Web Worker.
  try { import("./train-bridge.js").then((m) => m.installTrainBridge(py)).catch((e) => console.warn("[nano] training bridge skipped:", e)); } catch (_) {}
  // Imported chat models (LoRA adapter GGUF): wllama (llama.cpp WASM) serves base + adapter in this tab (core/import_core.py, wllama-bridge.js).
  try { import("./wllama-bridge.js").then((m) => m.installWllamaBridge(py)).catch((e) => console.warn("[nano] wllama bridge skipped:", e)); } catch (_) {}
  try { import("./db-bridge.js").then((m) => m.installDbBridge(py)).catch((e) => console.warn("[nano] db bridge skipped:", e)); } catch (_) {}
  window.__vyomiNanoReady = true;
  window.__vyNanoReady = true; try { dispatchEvent(new Event("vyomi-nano-ready")); } catch (_) {}
  banner("Nano: in-browser backend ready — this console runs with no server.");
  setTimeout(() => { const b = document.getElementById("nano-banner"); if (b) b.style.display = "none"; }, 4000);

  // console-next SPA (slice 1): this bundle also serves the new SPA at
  // BASE/console-next/. When THIS page is that SPA, boot it now — the SW is
  // controlling + Pyodide is up, so its first /api/console/capabilities read is
  // served in-browser (dispatched to console_next_adapter). The SPA reads its
  // asset/API base from the __VY_* globals its index.html already set.
  if (IS_CONSOLE_NEXT && window.__VY_ASSET_BASE) {
    try { await import(window.__VY_ASSET_BASE + "boot.js"); }
    catch (e) { banner("Nano: console-next SPA failed to load: " + e, true); }
  }
}

(async () => {
  if (!("serviceWorker" in navigator)) { banner("Nano needs a service-worker-capable browser.", true); return; }
  try {
    const sw = K.step("service", "service worker: registering " + BASE + "/sw.js");
    // register() / update() are NOT awaited: on a first visit Chrome parks the update job for ~60 s (measured: headless Chrome 158, register()
    // on the reloaded page then queues behind it), which held the whole boot - and every catalog call (AMI list, instance types) - back by a
    // minute. serviceWorker.ready already says "an active worker controls this scope", which is all the boot needs.
    const regP = navigator.serviceWorker.register(BASE + "/sw.js", { scope: BASE + "/", updateViaCache: "none" });
    regP.then((reg) => { if (wasControlledAtStart) return reg.update(); }).catch(() => {});
    await navigator.serviceWorker.ready;
    sw.ok(wasControlledAtStart ? "active, controlling this page" : "installed");
    // Arriving from the dashboard we're already CONTROLLED. If a console URL is
    // opened cold/directly, it started uncontrolled (boot()'s /api reads went to
    // the network) — reload once to a controlled load before booting Pyodide.
    if (!wasControlledAtStart) {
      const n = Number(sessionStorage.getItem("nano-boot-reload") || "0");
      if (n < 4) { K.info("service", "reloading once under the service worker"); K.carry(); sessionStorage.setItem("nano-boot-reload", String(n + 1)); location.reload(); return; }
    }
    sessionStorage.removeItem("nano-boot-reload");
    await bootBackend();
  } catch (e) {
    K.fail(e);
    banner("Nano boot failed: " + e, true);
  }
})();
