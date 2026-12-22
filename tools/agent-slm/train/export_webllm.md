# Export to WebLLM / MLC (q4f16_1)

Everything here is a plan, not a verified run. MLC changes flags often: for each command run `mlc_llm <sub> --help` and compare with
https://llm.mlc.ai/docs/ . Anything tagged UNVERIFIED must be checked before the first real run.

1. Train (`train/lora_sft.py`); it writes `train/out/run/merged` (LoRA merged into a 16-bit base, never into a 4-bit base).
2. Install MLC (UNVERIFIED install method; docs list nightly pip wheels per platform): `mlc-llm` + `mlc-ai` Python packages.
3. `MERGED=train/out/run/merged VERSION=4.1.5-1 ./train/export_webllm.sh` runs:
   - `mlc_llm convert_weight <merged> --quantization q4f16_1 -o <out>`  (UNVERIFIED flags) -> `params_shard_*.bin` + `tensor-cache.json`
     (the file name `tensor-cache.json` vs `ndarray-cache.json` changed between MLC versions: UNVERIFIED which your version emits).
   - `mlc_llm gen_config <merged> --quantization q4f16_1 --conv-template qwen2 --context-window-size 4096 -o <out>`
     (UNVERIFIED: the conv template name for Qwen2.5; its template must match the chat format used in training, `<|im_start|>` ChatML).
   - `mlc_llm compile <out>/mlc-chat-config.json --device webgpu -o <out>/<id>-webgpu.wasm`
     (UNVERIFIED: needs Emscripten and the MLC web runtime env vars; may need `--system-lib-prefix`; the prebuilt Qwen2.5 wasm
     libs published by MLC for the same quant/context can often be reused if the architecture is unchanged, check the WebLLM prebuilt list).
   - computes `manifest.json` (per-file sha256, bytes, `version`) and fails if any `params_shard_*.bin` is over 100 MB.
4. Shard size: MLC decides the shard size when converting. UNVERIFIED whether a flag controls it (historically ~5 MB-ish tensor chunks via
   `--max-shard-size`-like options are not guaranteed). Do not re-split shards by hand: `tensor-cache.json` records offsets into them.
5. Verify before publishing: load the artefacts in WebLLM (`CreateMLCEngine` with an `appConfig.model_list` entry pointing at the hosted
   `model` URL and `model_lib` wasm URL, UNVERIFIED field names for your WebLLM version), run `eval/score.py` against that engine output,
   and check the sha256 values in `manifest.json` against the uploaded objects.
6. Host with CORS enabled for the portal origin; a version bump is a new prefix (`models/<model_id>/<version>/`), never overwrite in place.
