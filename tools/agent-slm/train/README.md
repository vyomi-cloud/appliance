# train/ : fine-tune and publish the Vyomi SLM (reviewed code, NOT run)

Pieces: `data/*.jsonl` -> `prepare_data.py` (95/5 split by id hash, kind weights, drops near-duplicates of `eval/eval.jsonl`)
-> `lora_sft.py` + `config.yaml` (LoRA/QLoRA on Qwen2.5-1.5B/3B-Instruct, loss on assistant tokens only, saves adapter + merged)
-> `export_webllm.sh/.md` (q4f16_1 MLC weights, WebGPU wasm, `manifest.json` with per-file sha256 + version, shards <= 100 MB)
-> `eval/score.py` vs `eval/gate.json` -> upload (draft: `workflow.yml.draft`).

Commands (from `tools/agent-slm`): `python3 train/prepare_data.py`, `python3 train/lora_sft.py --dry-run`, `python3 -m unittest train.test_train -v`.

## Gate rule
Publish ONLY if `eval/score.py` exits 0 against `eval/gate.json` on the trained, exported model. A failed gate means no upload; the
workflow's publish step is conditional on the gate step's success, and the manifest is uploaded last.

## Hardware / time (ESTIMATE, not measured)
Assume ~2-6k records of ~400 tokens (~1-3M tokens/epoch), 3 epochs. 1.5B LoRA bf16 on one 24 GB GPU (A10/L4/4090): roughly 0.5-1.5 h;
3B: about 1-3 h, 4-bit QLoRA fits 16 GB. At ~$0.4-1.2/h rented, about $1-5 per run, plus 30-60 min of export/compile. Basis: typical
LoRA throughput of ~2-5k tokens/s on such cards; real data size is not known yet, so rerun the dry-run plan to get token counts.

## Not verified
Nothing here has executed against torch/TRL/PEFT/MLC. TRL argument names (`max_length`, `dataset_kwargs.skip_prepare_dataset`,
`processing_class`), `assistant_only_loss` (needs generation markers the stock Qwen template lacks, hence the manual label mask), every
`mlc_llm` flag, the conv template name, WebLLM `appConfig` fields, shard-size control, the generator and `score.py` CLIs used in the workflow,
the GPU runner/provider (TODO), and the R2 upload via the `aws` CLI. Verified: prepare_data, config parsing, dry-run, tests.
