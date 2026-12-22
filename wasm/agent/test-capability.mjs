/* Vyomi agent capability check (wasm/agent/capability.js): every branch, no GPU needed.
 *   node --test wasm/agent/test-capability.mjs */
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const { check, explainFailure, MSG } = createRequire(import.meta.url)("./capability.js");

const GiB = 1024 ** 3, MiB = 1024 ** 2;
const gpu = ({ buf = 4 * GiB, sto = 4 * GiB, f16 = true, adapter = true, throws = null } = {}) => ({
  requestAdapter: async () => { if (throws) throw new Error(throws); return adapter ? { limits: { maxBufferSize: buf, maxStorageBufferBindingSize: sto }, features: new Set(f16 ? ["shader-f16"] : []) } : null; },
});
const env = (g, extra = {}) => ({ navigator: { gpu: g, ...extra }, isSecureContext: true });

test("no navigator.gpu -> unsupported, plain message", async () => {
  const r = await check({ navigator: {}, isSecureContext: true });
  assert.equal(r.supported, false); assert.equal(r.reason, "no_webgpu"); assert.equal(r.message, MSG.unsupported);
  assert.match(r.message, /isn't supported on this device/); assert.match(r.message, /WebGPU/);
});
test("insecure page -> its own message", async () => {
  const r = await check({ navigator: { gpu: gpu() }, isSecureContext: false });
  assert.equal(r.reason, "insecure_context"); assert.equal(r.supported, false); assert.match(r.message, /HTTPS/);
});
test("API present but no adapter (blocklisted GPU / VM) -> unsupported", async () => {
  const r = await check(env(gpu({ adapter: false })));
  assert.equal(r.reason, "no_adapter"); assert.equal(r.supported, false); assert.equal(r.message, MSG.unsupported);
});
test("requestAdapter throws -> unsupported, error kept in detail", async () => {
  const r = await check(env(gpu({ throws: "boom" })));
  assert.equal(r.reason, "adapter_error"); assert.equal(r.supported, false); assert.equal(r.detail.error, "boom");
});
test("big GPU with f16 -> 3b", async () => {
  const r = await check(env(gpu(), { deviceMemory: 8 }));
  assert.deepEqual([r.supported, r.model, r.reason, r.message], [true, "3b", "ok", ""]);
});
test("unknown device memory is not a reason to refuse", async () => {
  const r = await check(env(gpu()));
  assert.equal(r.model, "3b"); assert.equal(r.detail.deviceMemoryGB, null);
});
test("low RAM (4 GB) with a big GPU -> 1.5b", async () => {
  assert.equal((await check(env(gpu(), { deviceMemory: 4 }))).model, "1.5b");
});
test("mid limits (512 MiB) with f16 -> 1.5b", async () => {
  assert.equal((await check(env(gpu({ buf: 512 * MiB, sto: 512 * MiB })))).model, "1.5b");
});
test("tiny limits (256 MiB) -> not enough graphics memory", async () => {
  const r = await check(env(gpu({ buf: 256 * MiB, sto: 256 * MiB })));
  assert.equal(r.supported, false); assert.equal(r.reason, "low_limits"); assert.equal(r.message, MSG.memory);
});
test("2 GB RAM -> not enough memory even with a big GPU", async () => {
  const r = await check(env(gpu(), { deviceMemory: 2 }));
  assert.equal(r.supported, false); assert.equal(r.reason, "low_limits");
});
test("no shader-f16: 1.5b only with 1 GiB limits, never 3b", async () => {
  assert.equal((await check(env(gpu({ f16: false })))).model, "1.5b");
  const r = await check(env(gpu({ f16: false, buf: 512 * MiB, sto: 512 * MiB })));
  assert.equal(r.supported, false); assert.equal(r.reason, "no_f16_low_limits"); assert.equal(r.message, MSG.memory);
});
test("failures while loading: device lost / out of memory -> reset message, anything else -> generic", () => {
  for (const e of [new Error("GPUDevice was lost"), "out of memory", { name: "OperationError", message: "x" }]) {
    const r = explainFailure(e); assert.equal(r.reason, "device_lost"); assert.equal(r.message, MSG.lost); assert.equal(r.supported, false);
  }
  const g = explainFailure(new Error("network down")); assert.equal(g.reason, "load_failed"); assert.equal(g.message, MSG.unsupported);
});
