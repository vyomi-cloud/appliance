# v4/agent-webgpu

Owner: claude session (agent webgpu gate) - Started: 2026-12-22 - Base: origin/v4-on-main (3e7bbb65e) - Status: in progress

## Purpose
First slice of the Vyomi agent (co-pilot for AWS/GCP/Azure that answers Vyomi questions and acts in the user's simulator). The model runs INSIDE the browser tab on WebGPU, so the only thing built here is the gate: detect whether this browser can run it, and if not show "The Vyomi agent isn't supported on this device" instead of starting a download that cannot work. No model, chat or actions yet.

## Architecture
- `wasm/agent/capability.js` (`globalThis.VyomiAgentCapability.check()`): navigator.gpu present -> requestAdapter() returns a real adapter -> adapter limits (maxBufferSize, maxStorageBufferBindingSize), shader-f16 and navigator.deviceMemory pick "3b" or "1.5b", else unsupported with a reason code and the user message. `explainFailure(err)` maps device-lost / out-of-memory during load to a plain message (no retry loop). No network.
- `wasm/agent/index.html`: the panel (shows Supported + model size, or the unsupported message). It does not chat: it says the model is not in this build yet.
- `wasm/vyomi-appbar.js`: one drawer item "Vyomi Agent" (Nano bundle only) opening `agent/index.html` in the existing modal.
- Tests: `node --test wasm/agent/test-capability.mjs` (every branch, no GPU); `wasm/ui-tests/validate-v4-nano-drawer.mjs` expects the new item (not run in this session).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Check by asking the adapter, not just `navigator.gpu` | API-present only | Browsers expose the API but return no adapter on blocklisted drivers and VMs |
| Size picked from adapter limits + deviceMemory | Reading free VRAM | A browser cannot report free GPU memory; thresholds are provisional guesses |
| Unsupported device gets a message, no fallback | Hosted API / Codespace worker fallback | Owner decision 2026-12-22 |

## Open issues
- [ ] Thresholds in capability.js (LIMITS) are provisional: calibrate on real devices once the model exists (owner: agent session)
- [ ] Chrome built-in AI (Prompt API / Gemini Nano) as a first engine before WebGPU: owner asked 2026-12-22, availability for web pages unverified (owner: owner decision)
- [ ] Anonymous "unsupported and why" counter not built: needs an existing telemetry path (owner: agent session)
- [ ] Model distribution (R2 + manifest + hashes), WebLLM runtime, retrieval index, tools, portal gateway: not started
- [ ] validate-v4-nano-drawer.mjs updated but not run (needs Playwright + a Nano bundle) (owner: agent session)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
