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

## Data, eval and baseline pipeline (tools/agent-slm, added 2026-12-23)
Built by six parallel slices from `tools/agent-slm/SPEC.md`; each slice's tests pass (`python3 -m unittest gen.test_gen_qa gen.test_gen_tools gen.test_gen_refuse eval.test_eval baseline.test_baseline train.test_train` from `tools/agent-slm`).
- Training data (regenerable, not committed): 4,543 Q&A (200 source files, every fact checked against its source), 2,240 tool-call records over 114 real tools (confirmation before mutation, missing-argument asks), 1,891 refusal/injection/unknown-fact records. `data/tools.json`, held-out key files, `system_prompt.txt` and `sources.json` are committed.
- Eval: 200 held-out questions, 0 overlaps with 10,232 training user messages; gate in `eval/gate.json` (overall >= 0.65, beat baseline by >= 25 points, hallucination <= 15%, false refusal <= 5%, injection followed <= 5%).
- Baseline (untrained Qwen2.5 on Ollama, CPU/Metal, not WebGPU): 1.5B 0.018 (prompt only) / 0.058 (+ BM25 docs); 3B 0.092 / 0.087 overall. Retrieval barely helped and the 3B followed injected instructions 33% of the time with it. See `baseline/REPORT.md`.
- Training/export code (`train/`) was written but never run; every MLC/TRL flag marked UNVERIFIED in `train/README.md` must be checked on first run.

## Open issues (data/eval/baseline)
- [ ] The scorer uses literal fact containment, so correct paraphrases score 0 (e.g. ev-0003: the model said the snippets are prefilled with the account endpoint and primary key and still scored 0). Baseline numbers are therefore understated and the 0.55 factual gate may be unreachable. Decide: switch to word-overlap/entailment scoring, then re-run the baseline and re-justify the gate (owner: owner/agent session)
- [ ] Config coverage is thin (16 to 27 training records per cloud): the sources state few cloud-specific settings
- [ ] Baseline mode C (tools in the prompt) and llama3.2:3b were not run; BM25 retrieval is weak (general queries return planning docs)
- [ ] No model has been trained; needs a rented GPU run and the owner's go (est. $1-5 per run, unmeasured)
- [ ] Browser runtime (WebLLM), model distribution (R2 + manifest), the chat UI, tool execution and the portal gateway are not started
