/* Vyomi agent: can THIS browser run the in-browser model?  (wasm/agent/capability.js)
 *
 * The agent runs its model inside the tab on WebGPU, so before anything is downloaded we ask the browser three questions and
 * give a plain answer:  { supported, model, reason, message, detail }.
 *   model   "3b" | "1.5b" | null     which model size the device can hold (null = none: the agent is not supported here)
 *   reason  "ok" | "insecure_context" | "no_webgpu" | "no_adapter" | "adapter_error" | "low_limits" | "no_f16_low_limits"
 *   message the text to show the user (the same sentence the console shows everywhere)
 * A browser cannot report free GPU memory, so the size is a GUESS from adapter limits (maxBufferSize, maxStorageBufferBindingSize),
 * shader-f16 support and navigator.deviceMemory. The thresholds below are provisional (see docs/architecture/v4.0/branches/agent-webgpu.md)
 * and are the only numbers to tune once the real model has been measured on real devices.
 * Nothing here touches the network. Browser: globalThis.VyomiAgentCapability; Node tests: require / import the same file.
 */
(function (root) {
  var GiB = 1024 * 1024 * 1024, MiB = 1024 * 1024;
  var LIMITS = {
    "3b":   { buffer: 1 * GiB,   storage: 1 * GiB,   memGB: 8, needsF16: true },
    "1.5b": { buffer: 512 * MiB, storage: 512 * MiB, memGB: 4, needsF16: false },
    "1.5b-f32": { buffer: 1 * GiB, storage: 1 * GiB, memGB: 4 }   // no shader-f16: the f32 build is about twice the size, so ask for more headroom
  };
  var MSG = {
    unsupported: "The Vyomi agent isn't supported on this device. It runs the AI model inside your browser using WebGPU, which this browser or computer doesn't provide. Try the latest Chrome or Edge on a computer with a recent graphics chip.",
    memory: "This device doesn't have enough graphics memory for the agent.",
    secure: "The Vyomi agent needs a secure (HTTPS) page to use WebGPU. Open Vyomi over https://, or on localhost.",
    lost: "The agent stopped because the graphics device ran out of memory or was reset. Close other tabs or apps that use the GPU and try again."
  };
  function out(reason, model, detail) {
    var supported = !!model;
    var message = supported ? "" : (reason === "low_limits" || reason === "no_f16_low_limits" ? MSG.memory : reason === "insecure_context" ? MSG.secure : MSG.unsupported);
    return { supported: supported, model: model || null, reason: reason, message: message, detail: detail || {} };
  }
  function num(v) { return typeof v === "number" && isFinite(v) ? v : 0; }

  // env = { navigator, isSecureContext } (injectable so every branch is testable without a GPU).
  async function check(env) {
    env = env || {};
    var nav = env.navigator || (typeof navigator !== "undefined" ? navigator : {});
    var secure = env.isSecureContext !== undefined ? env.isSecureContext : (typeof isSecureContext !== "undefined" ? isSecureContext : true);
    if (!secure) return out("insecure_context");
    if (!nav || !nav.gpu || typeof nav.gpu.requestAdapter !== "function") return out("no_webgpu");
    var adapter;
    try { adapter = await nav.gpu.requestAdapter(); }
    catch (e) { return out("adapter_error", null, { error: String((e && e.message) || e) }); }
    if (!adapter) return out("no_adapter");          // the API exists but there is no usable GPU (blocklisted driver, virtual machine, ...)
    var lim = adapter.limits || {}, buf = num(lim.maxBufferSize), sto = num(lim.maxStorageBufferBindingSize);
    var f16 = !!(adapter.features && typeof adapter.features.has === "function" && adapter.features.has("shader-f16"));
    var memGB = typeof nav.deviceMemory === "number" ? nav.deviceMemory : null;   // not exposed by every browser: unknown is not a reason to refuse
    var detail = { maxBufferSize: buf, maxStorageBufferBindingSize: sto, shaderF16: f16, deviceMemoryGB: memGB };
    var memOk = function (need) { return memGB === null || memGB >= need; };
    var fits = function (L) { return buf >= L.buffer && sto >= L.storage && memOk(L.memGB); };
    if (f16 && fits(LIMITS["3b"])) return out("ok", "3b", detail);
    if (f16 && fits(LIMITS["1.5b"])) return out("ok", "1.5b", detail);
    if (!f16 && fits(LIMITS["1.5b-f32"])) return out("ok", "1.5b", detail);
    return out(f16 ? "low_limits" : "no_f16_low_limits", null, detail);
  }

  // A failure while loading or answering (out of memory, device lost): the same plain message, never a retry loop.
  function explainFailure(err) {
    var t = err && typeof err === "object" ? [err.name, err.message, err.reason].filter(Boolean).join(" ") : String(err || "");
    var gpuLost = /device.*lost|gpu.*lost|out of memory|oom|OperationError|DXGI_ERROR|Context lost/i.test(t);
    return { supported: false, model: null, reason: gpuLost ? "device_lost" : "load_failed", message: gpuLost ? MSG.lost : MSG.unsupported, detail: { error: t.slice(0, 300) } };
  }

  var api = { check: check, explainFailure: explainFailure, MSG: MSG, LIMITS: LIMITS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.VyomiAgentCapability = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
