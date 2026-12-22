# Vyomi agent SLM: data + eval + baseline (contract shared by all slices)

Goal: a small model (1.5B / 3B, runs in the browser on WebGPU) that answers ONLY about Vyomi and proposes tool calls. This tree builds the
training data, the held-out eval, the scorer and a baseline of the UNTRAINED base models. No training is run here (needs a GPU).

## Layout (each slice owns its folder; never edit another slice's files)
- `gen/`       GEN-QA, GEN-TOOLS, GEN-REFUSE: generators (python3, stdlib only, deterministic, seeded) + their tests
- `data/`      generated JSONL (committed, small). `data/sources.json` lists the source files + their sha256 used for the run
- `eval/`      EVAL: held-out set + scorer + tests
- `baseline/`  BASELINE: runner + results
- `train/`     TRAIN: LoRA config + GitHub Actions workflow DRAFT (not run)
Rules: python3 stdlib only unless a slice says otherwise; seeded + deterministic (same sources -> byte-identical output); no network in generators;
NEVER git add/commit/push (the lead does); never touch files outside your folder; no secrets; do not use Homebrew.

## Record schemas (JSONL, one object per line, UTF-8)
Chat record (training): {"id":"qa-000123","kind":"qa|tool|refuse","cloud":"aws|gcp|azure|any","messages":[{"role":"system|user|assistant|tool", "content":"..."}],
  "source":"<repo-relative file>#<anchor>", "facts":["short ground-truth fact strings the answer must contain"]}
Tool call (assistant turn): content is a JSON string {"tool":"<name>","arguments":{...}} that validates against the tool list in `data/tools.json`.
`data/tools.json`: [{"name","description","parameters":{JSON-schema},"cloud":"aws|gcp|azure|any","mutating":true|false,"source":"..."}] (mutating=true needs user confirmation).
Eval record: {"id":"ev-0001","cloud","category":"feature|api|config|howto|tool|refuse|injection","question","expected_facts":["..."],"expected_tool":null|{"tool","arguments_subset":{}},"must_refuse":bool,"source":"..."}
Eval questions must NOT appear in the training data (exact or near-duplicate); the scorer checks this.
System prompt (all records): the text in `data/system_prompt.txt` (owned by GEN-REFUSE): Vyomi-only, cite nothing it cannot ground, ask before mutating, refuse off-topic.

## Sources of truth (read-only)
services/registry.json, cmd/vyomi/mcp_matrix.json (+ mcp_caps.json.gz, mcp_docs.json.gz via gzip), core/capabilities/**, wasm/docs/**, docs/**, README.md,
courses/**/README.md, providers/{capabilities,aws,gcp,azure}.py, .env.example, docker-compose.appliance.yml. Facts must be extracted, never invented.
