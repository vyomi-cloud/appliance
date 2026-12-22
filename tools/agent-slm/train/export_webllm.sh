#!/usr/bin/env bash
# Merged HF model -> quantised MLC/WebLLM artefacts + sharded manifest. NOT RUN here (needs mlc_llm + a GPU/Metal/Vulkan device to compile).
# Every mlc_llm flag below is UNVERIFIED against the CURRENT docs: run `mlc_llm <sub> --help` first and fix this script, do not trust it blindly.
set -euo pipefail

MERGED="${MERGED:?path to merged HF model dir (train/out/run/merged)}"
OUT="${OUT:-train/out/webllm}"
VERSION="${VERSION:?model version string, e.g. 4.1.5-1}"
MODEL_ID="${MODEL_ID:-vyomi-slm-1.5b-q4f16_1}"
QUANT="${QUANT:-q4f16_1}"
CONV_TEMPLATE="${CONV_TEMPLATE:-qwen2}"        # UNVERIFIED: conv_template name for Qwen2.5 in current MLC
MAX_SHARD_BYTES="${MAX_SHARD_BYTES:-100000000}" # 100 MB hard limit per shard
CTX="${CTX:-4096}"

command -v mlc_llm >/dev/null || { echo "mlc_llm not installed (see export_webllm.md)"; exit 1; }
mkdir -p "$OUT"

# 1. quantise + convert weights (UNVERIFIED flags: --quantization, --output; positional model path)
mlc_llm convert_weight "$MERGED" --quantization "$QUANT" -o "$OUT"

# 2. generate mlc-chat-config.json + tokenizer files (UNVERIFIED: --conv-template, --context-window-size)
mlc_llm gen_config "$MERGED" --quantization "$QUANT" --conv-template "$CONV_TEMPLATE" \
  --context-window-size "$CTX" -o "$OUT"

# 3. compile the WebGPU model library (UNVERIFIED: --device webgpu, needs emscripten + the MLC wasm runtime env, see md)
mlc_llm compile "$OUT/mlc-chat-config.json" --device webgpu -o "$OUT/${MODEL_ID}-webgpu.wasm"

# 4. shard check: convert_weight writes params_shard_*.bin; the size is governed by the converter (UNVERIFIED whether a flag exists).
#    We REFUSE to publish if any shard exceeds the limit rather than re-splitting (re-splitting breaks tensor-cache.json offsets).
python3 - "$OUT" "$VERSION" "$MODEL_ID" "$MAX_SHARD_BYTES" <<'PY'
import hashlib, json, os, sys
out, version, model_id, limit = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
files = []
for name in sorted(os.listdir(out)):
    p = os.path.join(out, name)
    if not os.path.isfile(p) or name == "manifest.json":
        continue
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    size = os.path.getsize(p)
    if name.startswith("params_shard_") and size > limit:
        sys.exit("shard %s is %d bytes > limit %d" % (name, size, limit))
    files.append({"name": name, "bytes": size, "sha256": h.hexdigest(),
                  "kind": "shard" if name.startswith("params_shard_") else "meta"})
json.dump({"model_id": model_id, "version": version, "files": files}, open(os.path.join(out, "manifest.json"), "w"), indent=2, sort_keys=True)
print("manifest.json: %d files, %.1f MB total" % (len(files), sum(f["bytes"] for f in files) / 1e6))
PY
