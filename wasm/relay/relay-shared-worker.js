// Vyomi-Nano relay endpoint — as a SHARED WORKER.
//
// A SharedWorker is the only browser context that survives full-page navigation
// without a separate tab, so the relay endpoint (Pyodide + cores + the native-
// AWS-wire router + the outbound relay WebSocket) lives HERE. Every view
// (launch dashboard + each provider console) shows a frozen footer that connects
// to this single worker, so the tunnel stays connected as you move between views
// — no extra tab. Status + boot/splash logs are mirrored to all views over a
// same-origin BroadcastChannel('nano-relay'); commands (start/stop/query) arrive
// on each page's MessagePort.
//
// Same WS protocol as nano-endpoint.html (the standalone-tab variant kept for
// tests / advanced use):
//   relay → worker : {id, method, path, query, headers, body(base64)}
//   worker → relay : {id, status, headers, body(base64)}
import { installPGlite } from "../pglite-loader.js";
import { createAmqpBridge } from "./amqp-bridge.js";            // Service Bus AMQP 1.0 streams tunnelled in by the relay
import { installParquet } from "../parquet/parquet-loader.js";   // RDS exports: real Parquet (lazy)
import "../pack-link.js";                                          // defines globalThis.VyomiPackConnector (security-pack rendezvous client)

// Same-origin runtime first (wasm/fetch_pyodide.py vendors it at <bundle>/vendor/pyodide/),
// the public CDN as fallback — a CDN stall would otherwise leave the relay unable to boot.
const PYODIDE_CDN = "https://cdn.jsdelivr.net/pyodide/v0.26.2/full/";
const PYODIDE_LOCAL = new URL("../vendor/pyodide/", import.meta.url).href;
// pyodide-source.json (fetch_pyodide.py flips it to {"local": true}) says whether this bundle carries it.
const pyodideIndex = () => fetch(new URL("../pyodide-source.json", import.meta.url).href, { cache: "no-store" })
  .then((r) => r.json()).then((j) => (j && j.local ? PYODIDE_LOCAL : PYODIDE_CDN), () => PYODIDE_CDN);
// Cores live at ../core/ relative to THIS worker (works at web root AND /nano/).
const CORE_BASE = new URL("../core/", self.location.href).href.replace(/\/$/, "");
const CORES = [
  "object_store.py", "s3_object_core.py", "s3_tables_core.py", "s3_insights_core.py", "s3_ext_core.py", "s3_vectors_core.py", "imagebuilder_core.py", "reservations_core.py", "networkmanager_core.py", "backup_core.py", "marketplace_core.py", "s3files_core.py", "ec2_metrics_core.py", "observability_core.py", "organizations_core.py", "qr_png.py", "nosql_store.py", "dynamodb_expr.py", "dynamodb_core.py", "dax_core.py",
  "llm_core.py", "cloudtrail_events_core.py", "iam_events_core.py", "agent_spec_core.py", "agentcore_eval_core.py", "agentcore_ext_core.py", "cedar_wasm_shim.py", "agentcore_command_core.py", "code_sandbox_core.py", "agentcore_runtime_host.py", "gcp_agentengine_core.py", "gcp_agentplatform_core.py", "gcp_agentgov_core.py", "agentcore_gateway_targets.py", "identity_core.py", "waf_core.py", "securityir_core.py", "otel_bridge.py", "xray_admin_core.py", "ai_model_catalog.py", "ai_models_core.py", "bedrock_guardrails_core.py", "bedrock_ctl_core.py", "training_core.py", "import_core.py", "azure_openai_agents_core.py", "bedrock_agents_core.py", "knowledge_core.py", "opensearch_core.py", "redshift_core.py", "zeroetl_core.py", "dms_core.py",
  "backup_vaults_core.py",
  "kms_keystore.py", "kms_core.py", "kv_store.py", "secrets_core.py", "k8s_tier_gate.py",
  "sql_store.py", "mysql_dialect.py", "db_endpoints.py", "rds_core.py", "iam_store.py", "iam_core.py",
  "lease.py", "public_origin.py", "messaging_store.py", "sqs_core.py", "sns_core.py", "elbv2_core.py", "rds_data_core.py",
  // GCP + Azure cores — imported by aws_wire_router (must load before it).
  "gcp_storageinsights_core.py", "gcp_storage_core.py", "firestore_rules_core.py", "gcp_firestore_core.py", "gcp_datastore_core.py", "gcp_audit_core.py", "event_bus_engine.py", "gcp_eventarc_core.py", "gcp_apigateway_core.py", "gcp_apigateway_gateway.py", "gcp_hub_core.py", "gcp_kms_import.py", "gcp_kms_core.py",
  "gcp_secretmanager_core.py", "gcp_pubsub_core.py", "gcp_iam_core.py", "gcp_asset_query_core.py", "gcp_wif_core.py", "gcp_trace_core.py", "gcp_apphub_core.py", "gcp_clouddeploy_core.py", "gcp_backupdr_core.py", "gcp_cloudbuild_core.py", "gcp_binauthz_core.py", "gcp_bigquery_core.py", "gcp_osconfig_core.py", "gcp_capacity_core.py", "gcp_commit_core.py", "gcp_servicehealth_core.py", "gcp_dlp_core.py", "gcp_computesim_core.py", "gcp_enrich_core.py", "gcp_hybrid_core.py", "gcp_posture_core.py", "gcp_security_core.py", "gcp_security_enforce.py", "gcp_privateca_core.py", "gcp_cel_core.py", "gcp_cloudsql_core.py", "gcp_artifactregistry_core.py", "gcp_logging_core.py", "gcp_compute_core.py", "instance_catalog.py", "compute_sizes.py", "gcp_compute_instances_core.py", "gcp_compute_ext_core.py", "gcp_resourcemanager_core.py", "gcp_orgpolicy_core.py", "aws_governance_core.py", "verifiedpermissions_core.py", "securitylake_core.py", "fms_core.py", "acm_core.py", "acm_pca_core.py", "shield_core.py", "aws_config_core.py", "aws_config_guard_core.py", "aws_config_rules_core.py", "aws_config_packs_core.py", "aws_config_adv_core.py", "auditmanager_core.py", "azure_purview_core.py", "detective_core.py", "macie_core.py", "signer_core.py", "azure_mgmt_groups_core.py", "aws_eks_core.py", "bedrock_bda_core.py", "bedrock_build_core.py", "gcp_pam_core.py", "gcp_scc_core.py", "gcp_scc_v1_core.py", "gcp_dns_core.py", "gcp_functions_core.py", "gcp_wire_ext.py", "gcp_ext_specs.py", "gcp_compute_fill_core.py",
  "azure_netaccess.py", "azure_purview_core.py", "azure_diag_pipeline.py", "azure_blob_core.py", "azure_cosmos_core.py", "azure_keyvault_secrets_core.py",
  "azure_keyvault_keys_core.py", "azure_managedhsm_core.py", "azure_keyvault_certificates_core.py", "azure_queue_core.py", "azure_table_core.py", "azure_servicebus_core.py", "azure_servicebus_rules.py", "amqp10.py", "azure_servicebus_amqp.py",
  "eventbridge_core.py", "eventbridge_schemas_core.py", "scheduler_core.py", "lambda_core.py", "lambda_sdk.py", "gateway_common.py", "apigateway_gateway.py", "apigateway_core.py", "apigatewayv2_core.py", "apigatewayv2_gateway.py", "vpc_core.py", "vpc_vpn_core.py", "vpc_extras_core.py", "mgn_core.py", "vpc_lattice_core.py", "ec2_ops_core.py", "xray_core.py", "netfw_core.py", "dnsfw_core.py", "autoscaling_core.py", "ram_core.py", "dlm_core.py", "kinesis_core.py", "cloudwatch_core.py", "cloudformation_core.py", "logs_core.py", "ssh_access_core.py", "ssm_core.py", "cloudtrail_events_core.py", "stepfunctions_core.py", "gcp_cloudscheduler_core.py", "gcp_inframanager_core.py", "gcp_container_core.py", "gcp_redis_core.py", "gcp_vertex_core.py", "gcp_iamcredentials_core.py", "gcp_identityplatform_core.py", "gcp_monitoring_core.py", "gcp_run_core.py", "gcp_gke_dataplane_core.py", "ec2_gap_core.py", "cloudfront_dist_core.py", "rds_gap_core.py", "apigateway_gap_core.py", "ssm_gap_core.py", "glue_catalog_core.py", "ec2_instance_connect_core.py", "dms_gap_core.py",
  "vpc_lattice_dataplane.py",
  "eventbridge_partner_core.py", "cloudformation_stacksets_core.py", "cloudformation_registry_core.py",
  "azure_cmk_core.py", "azure_sql_security_core.py", "azure_storage_svc_core.py", "azure_sql_ext_core.py", "azure_sql_mirror_core.py", "azure_sql_core.py", "azure_iam_core.py", "azure_acr_core.py", "azure_graph_ext_core.py", "azure_graph_core.py", "azure_cdn_edge_core.py",
  "azure_app_core.py", "nano_vm_runtime_core.py", "azure_webapp_core.py", "azure_appconfiguration_core.py", "azure_cognitiveservices_core.py", "azure_dns_core.py", "azure_monitor_core.py", "azure_operationalinsights_core.py",
  "azure_eventgrid_core.py", "azure_locks_core.py", "azure_deploy_core.py", "azure_tf_hcl.py", "azure_tf_core.py", "azure_templates_core.py", "azure_health_core.py", "azure_support_core.py", "azure_monitorproducts_core.py", "azure_devsimplified_core.py", "azure_alerts_core.py",
  "k8s_yaml.py", "azure_aks_k8s_core.py", "kube_state_core.py", "azure_aks_ext_core.py", "azure_promql.py", "azure_webhost_core.py", "azure_autoscale_core.py", "kubescape_catalog.py", "kubescape_core.py", "azure_security_core.py", "azure_security_automations_core.py",   // AKS objects + Defender for Cloud (+ workflow automations, lazy-imported by azure_security_core - endurance F207)
  "cost_model.py", "azure_cost_core.py", "azure_arm_data.py", "azure_storage_ext_core.py", "azure_policy_core.py", "azure_policy_builtins.py", "azure_policy_ext_core.py", "azure_defender_ext_core.py", "azure_netsvc_core.py", "azure_pcap_core.py", "azure_workbooks_core.py", "azure_rgtools_core.py", "azure_netcfg_core.py", "azure_webnet_core.py", "azure_webauth_core.py", "azure_aksmon_core.py", "azure_streamanalytics_core.py", "ci_core.py", "azure_acr_tasks_core.py", "azure_entra_tokens_core.py", "azure_apim_expr_core.py", "azure_waf_core.py", "azure_apim_gateway_core.py", "azure_tasks_core.py", "aws_codeconn_core.py", "lambda_cicd_core.py", "k8s_render.py", "azure_flux_core.py", "azure_webdeploy_core.py", "azure_kudu_core.py", "azure_diagnose_core.py", "gcp_project.py", "function_shims.py", "gcp_console_tabs.py", "nano_triggers.py", "azure_arm_ext_core.py", "azure_keyvault_x509_core.py", "azure_arm_core.py", "azure_lb_core.py", "azure_disks_core.py", "azure_compute_disks_vm.py", "azure_attackpath_core.py", "azure_nm_engine_core.py",   // Azure ARM control plane — nano_registry imports it
  "azure_firewall_eval.py",
  "azure_sentinel_core.py",
  "vuln_scan_core.py", "secscan_core.py", "ecr_core.py", "malware_scan_core.py", "schedule_core.py",
  "azure_cfgext_core.py",
  "azure_backup_core.py",
  "azure_sqlbackup_core.py",
  "azure_dpbackup_core.py",
  "ce_core.py",
  "vpc_encryption_core.py", "savingsplans_core.py", "ec2_ultraservers_core.py", "cloudfront_keys_core.py", "rds_restore_core.py", "appautoscaling_core.py",
  "azure_files_core.py", "azure_search_sources_core.py", "azure_search_vector_core.py", "azure_search_core.py", "azure_storagemover_core.py", "azure_marketplace_core.py", "azure_billing_ext_core.py",
  "aws_wire_router.py",
  "nano_events.py", "nano_registry.py", "nano_persist.py",   // shared registry + store persistence (console↔CLI parity)
];

// core sub-packages (core/netsim: the shared network engine the VPC / Compute / ARM cores import
// lazily for reachability analysis) — vendored by wasm/build_cores.py CORE_PKGS
const CORE_PKGS = ["tf_export/__init__.py", "tf_export/core.py", "tf_export/hcl.py", "tf_export/graph.py", "tf_export/wire_clients.py", "tf_export/hcl_parse.py", "tf_export/apply.py", "tf_export/aws_apply.py", "tf_export/aws_apply2.py", "tf_export/aws_apigw.py", "tf_export/aws_compute.py", "tf_export/aws_data.py", "tf_export/aws_dynamodb.py", "tf_export/aws_iam.py", "tf_export/aws_kms.py", "tf_export/aws_lambda.py", "tf_export/aws_messaging.py", "tf_export/aws_network.py", "tf_export/aws_ops.py", "tf_export/aws_storage.py", "netsim/__init__.py", "netsim/model.py", "netsim/evaluate.py", "netsim/from_aws.py", "netsim/from_gcp.py", "netsim/from_azure.py", "netsim/flowlogs.py", "netsim/mirror.py", "netsim/enforce.py"];

const bc = new BroadcastChannel("nano-relay");
// Defaults; the page (footer) may override any of these via the `start` message
// (it reads localStorage — workers can't). `session` scopes the cloud tunnel.
const DEFAULT_CFG = {
  localHealth:   "http://127.0.0.1:8090/health",
  localWs:       "ws://127.0.0.1:8090/register",
  localExternal: "http://127.0.0.1:8090",
  cloudWsBase:   "wss://relay.vyomi.cloud/register",
  cloudExternal: "https://relay.vyomi.cloud",
};
const IDLE_MS = 30 * 60 * 1000;   // pause the tunnel after 30 min with no relayed request
const state = {
  phase: "off", served: 0, stopped: false,
  idle: false,       // paused after IDLE_MS of no traffic — user reconnects manually
  noIdle: false,     // signed-in perk: never idle-pause (footer sets it from license)
  lastActivity: 0,   // ts of the last relayed request (or the connect moment)
  mode: null,        // "local" | "cloud" — which tunnel is active
  external: null,    // the URL an external app points at (differs per mode)
  session: null,     // cloud session id (from the page)
  note: null,        // actionable hint shown in the footer when a tunnel can't connect
  cfg: DEFAULT_CFG,
};
// The public relay (relay.vyomi.cloud) only accepts registrations from the prod
// origin, so from localhost the cloud tunnel can never connect — we detect that
// and tell the user to run a local tunnel instead of looping silently.
const IS_LOCAL_ORIGIN = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|$)/.test(self.location.origin);
const logbuf = [];                                   // ring buffer for late-joining views
function log(line, cls) {
  logbuf.push({ line, cls: cls || "" }); if (logbuf.length > 200) logbuf.shift();
  bc.postMessage({ type: "log", line, cls: cls || "" });
}
function announce() {
  bc.postMessage({ type: "status", state: state.phase, served: state.served,
                   mode: state.mode, external: state.external, note: state.note || null,
                   idle: state.idle });
}
setInterval(announce, 3000);

let py = null, handle = null, booting = null, ws = null;
let monitorTimer = null, localFails = 0, cloudFailStreak = 0;
let scheduleStoresSave = () => {};   // real impl installed once Pyodide is up (store-sync in bootPyodide)
let amqp = null;                    // AMQP-over-relay bridge (installed with Pyodide)
let saveNow = async () => {};        // likewise: persist + notify now (awaited before each relayed response)
let refreshStores = async () => {};  // likewise: re-read the shared snapshot (before each relayed request)

// ── Tunnel selection: prefer the LOCAL relay when present, else CLOUD ─────────
// A loopback fetch from an https tab is allowed (localhost is exempt from mixed
// content); the relay answers /health with CORS + PNA headers so the probe works.
async function probeLocal() {
  try {
    const c = new AbortController();
    const t = setTimeout(() => c.abort(), 1500);
    const r = await fetch(state.cfg.localHealth, { signal: c.signal, cache: "no-store" });
    clearTimeout(t);
    return r.ok;
  } catch (_) { return false; }
}
function wsUrlFor(mode) {
  return mode === "local"
    ? state.cfg.localWs
    : state.cfg.cloudWsBase + "?session=" + encodeURIComponent(state.session || "nano");
}
function externalFor(mode) {
  return mode === "local"
    ? state.cfg.localExternal
    : state.cfg.cloudExternal + "/" + encodeURIComponent(state.session || "nano");
}

// zoneinfo has no zone files in Pyodide without the tzdata package (Cloud Scheduler and
// the like would reject every time zone but UTC). py.loadPackage("tzdata") never settles
// in this module worker, so unpack the wheel Pyodide's own lock file names, and never let
// it hold up the tunnel (20 s cap; without it only non-UTC zones are affected).
let PYODIDE_INDEX_URL = "";   // set by bootPyodide(); installTzdata() runs later in a different scope
async function installTzdata() {
  const PYODIDE_INDEX = PYODIDE_INDEX_URL;
  const job = (async () => {
    const lock = await (await fetch(PYODIDE_INDEX + "pyodide-lock.json")).json();
    const file = lock.packages && lock.packages.tzdata && lock.packages.tzdata.file_name;
    if (!file) throw new Error("tzdata not in pyodide-lock.json");
    py.unpackArchive(await (await fetch(PYODIDE_INDEX + file)).arrayBuffer(), "wheel");
  })();
  const cap = new Promise((_, no) => setTimeout(() => no(new Error("timed out")), 20000));
  try { await Promise.race([job, cap]); } catch (e) { log("tzdata skipped: " + e, "dim"); }
}

async function bootPyodide() {
  if (booting) return booting;
  booting = (async () => {
    log("loading Pyodide…", "dim");
    const PYODIDE_INDEX = PYODIDE_INDEX_URL = await pyodideIndex();
    const { loadPyodide } = await import(PYODIDE_INDEX + "pyodide.mjs");
    py = await loadPyodide({ indexURL: PYODIDE_INDEX });   // explicit indexURL: required in a worker
    try { await py.loadPackage("sqlite3"); } catch (e) { log("sqlite3 load skipped: " + e, "dim"); }
    try { await py.loadPackage("cryptography"); } catch (e) { log("cryptography load skipped (Signer falls back to the HMAC stand-in): " + e, "dim"); }   // real ECDSA/RSA for AWS Signer; before the cores import
    try { py.unpackArchive(await (await fetch(new URL("../pylib/pypdf-7.1.0-py3-none-any.whl", import.meta.url))).arrayBuffer(), "wheel"); }   // pure-Python pypdf for PDF knowledge-base docs (not a Pyodide package)
    catch (e) { log("pypdf unavailable (PDF knowledge-base documents will fail): " + e, "dim"); }
    await installTzdata();
    const hasPg = await installPGlite();
    py.globals.set("_USE_PGLITE", hasPg);
  try { installParquet(new URL("../parquet/", import.meta.url).href); } catch (e) { /* exports then fail with a clear cause */ }
    try { const { installCedar } = await import(new URL("../cedar/cedar-eval.mjs", import.meta.url).href); await installCedar(new URL("../cedar/", import.meta.url).href); }
    catch (e) { log("Cedar evaluator unavailable (ENFORCE gateways fail closed): " + e, "dim"); }
    try {   // Kubescape (OPA-wasm) evaluator for Defender for Cloud's Kubernetes posture — optional
      const { installKubescape } = await import(new URL("../kubescape/ks-eval.mjs", import.meta.url).href);
      await installKubescape(new URL("../kubescape/", import.meta.url).href);
    } catch (e) { log("Kubescape evaluator unavailable: " + e, "dim"); }
    py.FS.mkdir("/core"); py.FS.writeFile("/core/__init__.py", "");
    for (const f of CORES)
      py.FS.writeFile("/core/" + f, await (await fetch(CORE_BASE + "/" + f)).text());
    for (const f of CORE_PKGS) {
      try { py.FS.mkdir("/core/" + f.split("/")[0]); } catch (e) { /* exists */ }
      py.FS.writeFile("/core/" + f, await (await fetch(CORE_BASE + "/" + f)).text());
    }
    py.runPython(`
import sys, json, base64; sys.path.insert(0, "/")
from core.aws_wire_router import AwsWireRouter
from core import rds_core as _rds
from core import nano_registry as _reg, nano_persist as _persist
# Build the router from the SHARED registry so the console adapter (aws_core_adapter,
# which also draws from nano_registry) and this relay serve ONE store set, and so
# nano_persist snapshots/restores the SAME live stores across contexts. Previously
# this worker built a fresh AwsWireRouter() → a private, unsynced store, so a bucket
# created in the console UI was invisible to the SDK/CLI here.
_STORES = _reg.get()
if _USE_PGLITE:
    from core.sql_store import PGliteSqlStore
    _STORES["rds"] = PGliteSqlStore(ns="rds")             # RDS = real Postgres (shared seam)
    _STORES["gcp_sql"] = PGliteSqlStore(ns="gcp_sql")     # Cloud SQL = real Postgres too (MySQL instances keep their dialect fallback)
_ROUTER = AwsWireRouter(stores=_STORES)
from core.azure_servicebus_amqp import NanoBridge as _NanoBridge
_NanoBridge.install(lambda: _ROUTER.az_sb)    # Service Bus AMQP 1.0 engine on the router's store; the relay bridges the bytes in
from core import k8s_tier_gate as _k8sg
_k8sg.arm_nano()          # managed Kubernetes = Pro/Max/Enterprise; fails closed (Free) until the licence tier is read below
def _set_k8s_tier(tier, primary): _k8sg.set_tier(tier, primary)
def _capture(): return json.dumps(_persist.capture_registry())
def _restore(blob_json):
    try: _persist.restore_registry(json.loads(blob_json or "{}"))
    except Exception: pass
    # Databases the console created in its own context: open + publish them here, where PGlite and the tunnel live.
    for _k in ("rds", "gcp_sql"):
        _s = _STORES.get(_k)
        if hasattr(_s, "ensure_bridges"):
            try: _s.ensure_bridges()
            except Exception: pass
async def _handle(req_json):
    r = json.loads(req_json)
    body = base64.b64decode(r.get("body") or "")
    resp = await _ROUTER.ahandle(r["method"], r["path"], r.get("query") or {},
                                 r.get("headers") or {}, body)
    return json.dumps({"status": resp["status"], "headers": resp["headers"],
                       "body": base64.b64encode(resp["body"] or b"").decode()})
import builtins; builtins._handle = _handle
builtins._capture = _capture; builtins._restore = _restore
`);
    // API Gateway data plane: backend calls go out through the local tunnel / hosted relay (wasm/gw-bridge.js). Workers have no localStorage: use the page-provided config.
    try { import(new URL("../gw-bridge.js", import.meta.url).href).then((m) => m.installGatewayBridge({ local: () => state.cfg.localExternal, hosted: () => state.cfg.cloudExternal, session: () => state.session })).catch((e) => log("gateway bridge skipped: " + e, "dim")); } catch (_) {}
    // Host access to in-browser databases (psql / mysql / ORMs via vyomi-tunnel): see wasm/db-bridge.js.
    try { import(new URL("../db-bridge.js", import.meta.url).href).then((m) => m.installDbBridge(py)).catch((e) => log("db bridge skipped: " + e, "dim")); } catch (_) {}
    // CPU: time spent running Python here (each CLI / SDK request), reported every 5 s with
    // the heap size — the Health view's Host utilization reads it (sw.js /api/host/cpu).
    let _busyMs = 0, _busySince = performance.now();
    const _timed = (fn) => (...a) => { const t = performance.now(); let r;
      try { r = fn(...a); } catch (e) { _busyMs += performance.now() - t; throw e; }
      if (r && typeof r.then === "function") return r.finally(() => { _busyMs += performance.now() - t; });
      _busyMs += performance.now() - t; return r; };
    py.runPython = _timed(py.runPython.bind(py)); py.runPythonAsync = _timed(py.runPythonAsync.bind(py));
    setInterval(() => {
      const now = performance.now(), heap = (py._module && py._module.HEAP8 && py._module.HEAP8.byteLength) || 0;
      idbPut("load:relay", { ts: Date.now(), busy_ms: Math.round(_busyMs), window_ms: Math.round(now - _busySince), wasm_heap_bytes: heap }).catch(() => {});
      _busyMs = 0; _busySince = now;
    }, 5000);
    handle = (reqJson) => py.runPythonAsync(`await _handle(${JSON.stringify(reqJson)})`);
    // Faithful IAM request hook (off by default, zero Python calls while off): wasm/nano-iam-hook.js
    try {
      const m = await import("../nano-iam-hook.js"), hook = m.createIamHook({ py, base: CORE_BASE.replace(/\/core$/, "") }), plain = handle;
      handle = async (reqJson) => {
        const r = JSON.parse(reqJson), d = await m.guardWire(hook, { method: r.method, path: r.path, query: r.query, headers: r.headers, body_b64: r.body });
        return d ? JSON.stringify({ status: d.status, headers: d.headers, body: d.body_b64 }) : plain(reqJson);
      };
    } catch (_) { /* hook unavailable: serve unguarded, as before */ }
    log("cores loaded (S3·DynamoDB·KMS·Secrets·SQS·SNS·IAM·RDS — real handlers in Pyodide)", "ok");
    log(hasPg ? "RDS engine: PGlite (real Postgres)" : "RDS engine: sqlite3 (PGlite unavailable)", hasPg ? "ok" : "dim");

    // ── Store persistence + cross-context sync (console ↔ SDK/CLI parity) ──
    // Snapshot the shared registry → nano-spaces IndexedDB after each served
    // request, rehydrate on boot, and reload when the console broadcasts a change —
    // so a bucket created in the console UI is visible via the SDK/CLI through this
    // relay, and vice-versa. Same DB/store/key/channel the console (nano-boot.js)
    // uses. All guarded — persistence NEVER blocks serving. Workers have indexedDB
    // + BroadcastChannel, so this runs in the SharedWorker just as in the tab.
    const _SK = "nano:stores";
    const _idb = (mode, fn) => new Promise((res) => {
      const r = indexedDB.open("nano-spaces", 1);
      r.onupgradeneeded = () => { const d = r.result;
        if (!d.objectStoreNames.contains("spaces")) d.createObjectStore("spaces", { keyPath: "space_id" });
        if (!d.objectStoreNames.contains("meta"))   d.createObjectStore("meta",   { keyPath: "k" }); };
      r.onsuccess = () => { try { fn(r.result.transaction("meta", mode).objectStore("meta"), res); } catch (_) { res(null); } };
      r.onerror = () => res(null);
    });
    const idbGet = (k) => _idb("readonly",  (s, res) => { const g = s.get(k); g.onsuccess = () => res(g.result ? g.result.v : null); g.onerror = () => res(null); });
    const idbPut = (k, v) => _idb("readwrite", (s, res) => { s.put({ k, v }); res(null); });
    let _storesBC = null; try { _storesBC = new BroadcastChannel("nano-stores"); } catch (_) {}
    let _restoring = false, _storeTimer = null;
    const capStores = () => { try { return py.runPython("_capture()"); } catch (_) { return null; } };
    // Publish only a change from the state last saved or restored here: a read must never write
    // back a snapshot older than the console's latest change (it would undo it). Same as nano-boot.js.
    let _lastStores = null;
    let _saveGen = 0;   // a snapshot read before a save started is stale: applying it would "delete" just-saved keys (see nano-boot.js restoreShared)
    const restoreShared = async () => { const g = _saveGen; const j = await idbGet(_SK); if (g === _saveGen) resStores(j); };
    const resStores = (j) => { if (!j) return; try { py.globals.set("_vy_blob", j); py.runPython("_restore(_vy_blob)"); _lastStores = capStores(); } catch (_) {} };
    async function saveStores(notify) { try { const j = capStores(); if (!j || j === _lastStores) return; _lastStores = j; _saveGen++; py.runPython("_persist.mark_saved_registry()"); await idbPut(_SK, j); if (notify && _storesBC) { try { _storesBC.postMessage({ k: _SK, t: Date.now() }); } catch (_) {} } } catch (_) {} }
    scheduleStoresSave = () => { if (_storeTimer) return; _storeTimer = setTimeout(() => { _storeTimer = null; saveStores(true); }, 400); };
    saveNow = () => saveStores(true);
    amqp = createAmqpBridge({ py, send: (data) => { try { ws && ws.send(data); } catch (_) {} },
                              onActivity: () => { state.lastActivity = Date.now(); }, onDirty: () => scheduleStoresSave() });
    globalThis.__nano_stores_dirty = () => { try { scheduleStoresSave(); } catch (_) {} };
    refreshStores = async () => { if (_restoring) return; _restoring = true; try { await restoreShared(); } catch (_) {} finally { _restoring = false; } };
    if (_storesBC) _storesBC.onmessage = async (e) => { if (!e.data || e.data.k !== _SK || _restoring) return; _restoring = true; try { await restoreShared(); } finally { _restoring = false; } };
    try { resStores(await idbGet(_SK)); } catch (_) {}   // boot: rehydrate before serving
    // Licence tier -> managed-Kubernetes gate. The SW keeps the portal-issued JWT in the same nano-spaces/meta store.
    const _syncK8sTier = async () => {
      let tier = "free", primary = "";
      try {
        const jwt = await idbGet("license_jwt");
        const c = jwt ? JSON.parse(decodeURIComponent(escape(atob(jwt.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))))) : null;
        if (c && !(c.exp && c.exp * 1000 < Date.now())) { tier = c.tier || "free"; primary = c.primary_cloud || ""; }
      } catch (_) { /* unreadable -> Free (locked) */ }
      if (tier === "free") {      // same fallback as sw.js accountClaims(): a signed-in Pro/Max portal account without an activated licence
        try { const r = await fetch("/api/mesh/status", { credentials: "same-origin", cache: "no-store" }); const j = r.ok ? await r.json() : null; if (j && (j.tier === "pro" || j.tier === "max")) { tier = j.tier; primary = j.primary_cloud || ""; } } catch (_) {}
      }
      try { py.runPython(`_set_k8s_tier(${JSON.stringify(String(tier))}, ${JSON.stringify(String(primary))})`); } catch (_) {}
    };
    await _syncK8sTier(); setInterval(_syncK8sTier, 30000);
    // Live engine status for Dashboard > Service status (same check as nano-boot.js).
    const writeEngines = async () => {
      try { await idbPut("engines:relay", { ts: Date.now(), stores: JSON.parse(py.runPython("import json\nfrom core import nano_persist as _np\njson.dumps(_np.health_registry())")) }); }
      catch (e) { try { await idbPut("engines:relay", { ts: Date.now(), error: String(e && e.message || e).slice(0, 200) }); } catch (_) {} }
    };
    writeEngines(); setInterval(writeEngines, 30000);
  })();
  return booting;
}

// One request frame in, one response frame out: shared UNCHANGED by the local/cloud sockets and pack mode.
async function serveReq(req, send) {
  try {
    await refreshStores();   // serve the latest shared state: a save from a stale copy would undo other tabs' changes
    const resp = JSON.parse(await handle(JSON.stringify(req)));
    // Persist + notify the consoles BEFORE answering: when the CLI/SDK gets the response,
    // the change is already in the shared snapshot the console reads (parity, no race).
    await saveNow();
    send({ id: req.id, ...resp });
    state.served++; state.lastActivity = Date.now(); announce();
  } catch (e) {
    send({ id: req.id, status: 500,
      headers: { "content-type": "text/plain" }, body: btoa("nano endpoint error: " + e) });
  }
}

// ── Pack mode (security pack): dial the portal rendezvous instead of 127.0.0.1:8090 / relay.vyomi.cloud ──
// Local/cloud and pack are mutually exclusive. No idle pause (the session TTL governs); no local fallback.
let packConn = null;
const packPorts = new Set();
function packBroadcast(info) {
  const msg = { type: "pack-status", state: info.state, session_id: info.session_id, peer_runner: !!info.peer_runner,
                expires_at: info.expires_at, close_code: info.close_code, reason: info.reason };
  bc.postMessage(msg); for (const p of packPorts) { try { p.postMessage(msg); } catch (_) {} }
}
async function packConnect(m) {
  if (!globalThis.VyomiPackConnector) { log("pack: connector script missing", "err"); return; }
  stop();                                   // leave local/cloud first (closes that socket, clears the monitor)
  state.stopped = true; state.mode = "pack"; state.idle = false; state.noIdle = true; state.external = null;
  state.phase = "connecting"; state.note = "security pack session"; announce();
  if (packConn) packConn.disconnect(true);
  const conn = packConn = globalThis.VyomiPackConnector.create({
    WebSocket,
    handle: async (req, reply) => { await serveReq(req, reply); state.lastActivity = Date.now(); },
    log,
    onState: (info) => {
      let terminal = false;
      state.phase = info.state === "live" || info.state === "waiting_runner" ? "connected" : (info.state === "connecting" || info.state === "reconnecting" ? "connecting" : "off");
      if (info.state === "superseded") state.note = "taken over by another tab";
      else if (info.state === "ended" || info.state === "error") state.note = info.reason || null;
      else state.note = "security pack session";
      // A finished/failed pack session must hand the worker back to local/cloud mode: nothing else clears mode "pack".
      if (packConn === conn && (info.state === "ended" || info.state === "error" || info.state === "superseded")) { state.mode = null; state.phase = "off"; terminal = true; }
      announce(); packBroadcast(info);
      if (terminal) packPorts.clear();
    },
  });
  try { await bootPyodide(); } catch (e) { log("boot failed: " + (e && e.stack || e), "err"); state.phase = "off"; announce(); packBroadcast({ state: "error", reason: "boot failed" }); return; }
  if (state.mode !== "pack" || packConn !== conn) return;  // pack-disconnect / a newer pack-connect arrived while booting
  log("pack: dialling rendezvous for session " + m.session_id, "ok");
  conn.connect({ relay_ws: m.relay_ws, session_id: m.session_id, secret: m.secret, expires_at: m.expires_at });
}
function packDisconnect() {
  if (packConn) { packConn.disconnect(); packConn = null; }
  packPorts.clear();
  if (state.mode === "pack") { state.mode = null; state.phase = "off"; state.note = null; state.stopped = true; announce(); }
}

function connect() {
  if (state.stopped) return;
  // One live socket per worker. The relay (relay.vyomi.cloud) lets a newer
  // registration for a session supersede the older one, so two sockets here
  // would close each other forever (the "connecting/disconnecting" loop).
  if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) return;
  state.phase = "connecting"; announce();
  const url = wsUrlFor(state.mode);
  const sock = new WebSocket(url);
  sock.binaryType = "arraybuffer"; ws = sock;
  let opened = false;
  sock.onopen = () => {
    if (sock !== ws) { try { sock.close(1000, "stale"); } catch (_) {} return; }
    opened = true; cloudFailStreak = 0; state.note = null; state.idle = false;
    state.phase = "connected"; state.external = externalFor(state.mode);
    state.lastActivity = Date.now();
    log("registered [" + state.mode + "] · apps → " + state.external, "ok");
    announce();
  };
  sock.onclose = (ev) => {
    if (sock !== ws) return;                       // a replaced socket: never schedules a reconnect
    if (state.stopped) { state.phase = "off"; announce(); return; }
    // 1012 = another Nano window/browser registered this session after us. Grabbing
    // it straight back makes the two take turns forever; stop and say so instead.
    if (ev.code === 1012) {
      state.phase = "off"; state.note = "tunnel moved to another Nano window — Reconnect to take it back";
      log("Tunnel taken over by another Nano window or browser for this session. Reconnect here to take it back.", "dim");
      announce(); return;
    }
    if (state.idle) { state.phase = "idle"; announce(); return; }   // paused — wait for the user, no auto-reconnect
    // A registration that never opens: on LOCALHOST the local relay isn't running
    // (localhost never uses the cloud relay — it can't register there); on PROD the
    // cloud relay is down/blocked. After a couple of misses, surface an ACTIONABLE
    // note instead of a silent spinner; the 15s monitor keeps probing so it clears
    // the moment the tunnel appears.
    if (!opened && ++cloudFailStreak >= 2 && !state.note) {
      state.note = IS_LOCAL_ORIGIN
        ? "no local tunnel — run `vyomi-tunnel`"
        : "relay unreachable — retrying";
      log(IS_LOCAL_ORIGIN
        ? "Localhost uses the LOCAL tunnel. Start it: `vyomi-tunnel` (or `node local-relay.mjs`) — it connects automatically once up. (The public relay only serves vyomi.cloud.)"
        : "Relay unreachable — retrying. If it persists, start a local tunnel (`vyomi-tunnel`).", "err");
    }
    state.phase = "connecting"; log("disconnected (code " + ev.code + "); retrying…", "dim"); announce();
    setTimeout(connect, state.note ? 5000 : 1000);   // back off once the hint is shown
  };
  sock.onerror = () => { if (sock === ws) log("ws error [" + state.mode + "]", "err"); };
  sock.onmessage = async (ev) => {
    if (typeof ev.data !== "string") { try { amqp && amqp.binary(ev.data); } catch (e) { log("amqp: " + e, "err"); } return; }
    let req; try { req = JSON.parse(ev.data); } catch { return; }
    if (req.type === "ping") { sock.send(JSON.stringify({ type: "pong" })); return; }
    if (req.type === "amqp-open" || req.type === "amqp-close") { try { amqp && amqp.text(req); } catch (e) { log("amqp: " + e, "err"); } return; }
    await serveReq(req, (obj) => sock.send(JSON.stringify(obj)));
  };
}

// Re-probe local on a timer so the choice is DYNAMIC: install the local tunnel
// later and we switch up to it; kill it and we fall back to cloud — no reload.
function startMonitor() {
  if (monitorTimer) return;
  monitorTimer = setInterval(async () => {
    if (state.stopped) return;
    // Idle auto-pause: no relayed request for IDLE_MS → disconnect to conserve
    // resources. Honest timeout — the user reconnects with one click, no strings.
    if (state.phase === "connected" && !state.noIdle && Date.now() - state.lastActivity > IDLE_MS) { idlePause(); return; }
    const up = await probeLocal();
    if (state.mode === "cloud" && up) {
      log("local tunnel detected → switching to LOCAL", "ok");
      switchTo("local");
    } else if (state.mode === "local") {
      if (up) { localFails = 0; }
      else if (!IS_LOCAL_ORIGIN && ++localFails >= 2) {   // prod: fall back to cloud
        log("local tunnel gone → falling back to CLOUD", "dim");
        switchTo("cloud");
      }
      // localhost NEVER falls back to cloud (it can't register there) — stays local
      // and keeps retrying; the note tells the user to run `vyomi-tunnel`.
    }
  }, 15000);
}
function switchTo(mode) {
  if (mode === state.mode) return;
  state.mode = mode; localFails = 0; cloudFailStreak = 0; state.note = null;
  // Closing triggers onclose → reconnect, which now targets the new mode's URL.
  try { if (ws) ws.close(1000, "tunnel-switch"); } catch (_) {}
}
// Pause (not stop): keep Pyodide + the cores warm so Reconnect is instant. The
// onclose handler sees state.idle and does NOT auto-reconnect.
function idlePause() {
  state.idle = true; state.phase = "idle";
  log("Tunnel paused after 30 min idle — external apps can't reach the sim until you Reconnect (one click).", "dim");
  try { if (ws) ws.close(1000, "idle"); } catch (_) {}
  announce();
}

let starting = null;
async function start(msg) {
  msg = msg || {};
  if (starting) { if (msg.session) state.session = msg.session; announce(); return starting; }
  starting = _start(msg).finally(() => { starting = null; });
  return starting;
}
async function _start(msg) {
  if (state.mode === "pack") { log("pack session active: local/cloud tunnel is paused until it ends (pack-disconnect)", "dim"); announce(); return; }
  if (msg.session) state.session = msg.session;
  if (msg.config) state.cfg = { ...DEFAULT_CFG, ...msg.config };
  if (state.phase === "connected" || (state.phase === "connecting" && !state.stopped && ws)) { announce(); return; }
  if (msg.noIdle !== undefined) state.noIdle = !!msg.noIdle;
  state.stopped = false; state.note = null; cloudFailStreak = 0; state.idle = false;
  state.lastActivity = Date.now();
  state.phase = "connecting"; announce();
  try { await bootPyodide(); } catch (e) { log("boot failed: " + (e && e.stack || e), "err"); state.phase = "off"; announce(); return; }
  // Localhost ALWAYS uses the LOCAL tunnel — the public relay only serves
  // vyomi.cloud, so a cloud attempt from localhost just 403s. Prod origins use
  // local if present, else the cloud relay.
  const localUp = await probeLocal();
  state.mode = IS_LOCAL_ORIGIN ? "local" : (localUp ? "local" : "cloud");
  localFails = 0;
  if (state.mode === "local" && !localUp) {
    log("tunnel: LOCAL — no local tunnel running yet. Localhost uses the local relay; run `vyomi-tunnel` (the public relay only serves vyomi.cloud). It connects automatically once up.", "dim");
  } else {
    log(state.mode === "local"
      ? "tunnel: LOCAL (detected — fast, private, offline)"
      : "tunnel: CLOUD (Cloudflare — no local tunnel detected)", state.mode === "local" ? "ok" : "dim");
  }
  connect();
  startMonitor();
}

function stop() {
  state.stopped = true;
  if (monitorTimer) { clearInterval(monitorTimer); monitorTimer = null; }
  try { if (ws) ws.close(); } catch (_) {}
  state.phase = "off"; state.note = null; announce();
}

self.onconnect = (e) => {
  const port = e.ports[0]; port.start();
  port.onmessage = (ev) => {
    const m = ev.data || {};
    if (m.type === "pack-connect") { packPorts.clear(); packPorts.add(port); packConnect(m); }
    else if (m.type === "pack-disconnect") packDisconnect();
    else if (m.type === "start") start(m);
    else if (m.type === "stop") stop();
    else if (m.type === "noidle") { state.noIdle = !!m.on; if (state.idle && state.noIdle) start(m); }   // sign-in mid-session → cancel idle
    else if (m.type === "query") { announce(); bc.postMessage({ type: "logs", lines: logbuf.slice() }); }
  };
  // Greet the new view with current state + log history immediately.
  announce(); port.postMessage({ type: "logs", lines: logbuf.slice() });
};
