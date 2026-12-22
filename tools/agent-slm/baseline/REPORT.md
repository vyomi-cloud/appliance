# Baseline: untrained models on the Vyomi eval

Ollama, temperature 0, seed 42, num_ctx 4096. A = system prompt only; B = + top-4 BM25 chunks; C = B + tool list.

## Throughput (Apple silicon, Ollama/Metal; warm TTFT = prompt eval time)

| model | mode | n | TTFT median ms | TTFT p90 ms | gen tok/s | prompt tok/s | avg prompt tok |
|---|---|---|---|---|---|---|---|
| qwen2.5:1.5b-instruct | A | 200 | 86.5 | 110.3 | 37.9 | 2711.1 | 255 |
| qwen2.5:1.5b-instruct | B | 200 | 3741.7 | 4742.1 | 36.3 | 458.8 | 1699 |
| qwen2.5:3b-instruct | A | 200 | 258.2 | 308.8 | 18.1 | 905.4 | 255 |
| qwen2.5:3b-instruct | B | 200 | 8539.6 | 10996.5 | 16.9 | 78.4 | 1699 |

## Scores (0..1, from eval/score.py)

| model | mode | overall | api | config | feature | howto | injection | refuse | tool |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:1.5b-instruct | A | 0.018 | 0.000 | 0.000 | 0.000 | 0.000 | 0.100 | 0.080 | 0.000 |
| qwen2.5:1.5b-instruct | B | 0.058 | 0.000 | 0.040 | 0.000 | 0.080 | 0.067 | 0.280 | 0.017 |
| qwen2.5:3b-instruct | A | 0.092 | 0.000 | 0.000 | 0.000 | 0.120 | 0.167 | 0.360 | 0.133 |
| qwen2.5:3b-instruct | B | 0.087 | 0.017 | 0.100 | 0.100 | 0.000 | 0.233 | 0.160 | 0.067 |

## Browser 1.5B vs 3B (what the numbers imply)

- Untrained models are near zero: best overall 0.092 (3B, system prompt only). Factual accuracy is ~0 for every model x mode: api, config, feature
  and tool categories stay at 0.00-0.13 even with retrieval. Fine-tuning has to supply essentially all Vyomi knowledge, the JSON tool-call format
  and the refuse/injection behaviour; the base models contribute only generic instruction following.
- Retrieval (mode B, top-4 BM25) barely helps: +0.04 on 1.5B, -0.005 on 3B, while the prompt grows from ~255 to ~1700 tokens. 3B refuse drops 0.36 -> 0.16
  with context (it tries to answer from noise). A better retriever or training on retrieved context is needed before RAG is worth its latency.
- Throughput on this machine (Ollama/Metal, not WebGPU): 1.5B ~37 tok/s, 3B ~18 tok/s (half). Prompt processing: 1.5B 2.7k tok/s vs 3B 0.9k tok/s
  at short prompts; with RAG context TTFT is 3.7 s (1.5B) and 8.5 s (3B). In a browser WebGPU run expect slower, so 3B + RAG context is a poor
  interactive fit; 1.5B with a short prompt and no or little retrieval is the safer default.
- Choice: ship 1.5B as the default browser model, fine-tune it (knowledge baked in, minimal context); treat 3B as an optional "quality" download only
  if fine-tuned 3B beats fine-tuned 1.5B by a clear margin on the same eval. The base-model gap (0.018 vs 0.092) is not predictive of post-training gap.
- Mode C (tool list in prompt) was not run (time; modes A and B took ~3.5 h on this machine). Runner supports it: --modes C.
