#!/usr/bin/env python3
"""Run the Vyomi eval against untrained local models via Ollama, then score + report.

  python3 baseline/run_baseline.py [--eval eval/eval.jsonl] [--models m1,m2] [--modes A,B,C] [--limit N] [--no-score]
Modes: A system prompt only; B + top-4 retrieved chunks; C = B + tool list from data/tools.json.
Writes baseline/answers_<model>_<mode>.jsonl ({"id","answer"}), metrics_<model>_<mode>.jsonl, results.json, REPORT.md.
Resumable: ids already present in an answers file are not asked again.
"""
import argparse, json, os, re, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import retrieve  # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
DEFAULT_MODELS = ["qwen2.5:1.5b-instruct", "qwen2.5:3b-instruct"]
SEED = 42


def read_jsonl(path):
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if ln:
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        pass
    return out


def safe(model):
    return re.sub(r"[^A-Za-z0-9.]+", "-", model).strip("-")


def build_messages(mode, question, system, index, tools_text):
    sys_text = system
    if mode == "C" and tools_text:
        sys_text += "\n\nAvailable tools (JSON):\n" + tools_text
    msgs = [{"role": "system", "content": sys_text}]
    user = question
    if mode in ("B", "C"):
        ctx = "\n\n".join(f"[{r['source']}]\n{r['text'][:1400]}" for r in retrieve.top_k(question, 4, index))
        user = f"Context from the Vyomi docs:\n{ctx}\n\nQuestion: {question}"
    msgs.append({"role": "user", "content": user})
    return msgs


def chat(model, messages, timeout=600):
    body = json.dumps({"model": model, "messages": messages, "stream": False,
                       "options": {"temperature": 0, "seed": SEED, "num_ctx": 4096, "num_predict": 400}}).encode()
    req = urllib.request.Request(OLLAMA + "/api/chat", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def ask(model, messages, retries=2, chat_fn=chat):
    last = None
    for a in range(retries + 1):
        try:
            return chat_fn(model, messages)
        except Exception as e:  # network, HTTP error, bad JSON
            last = e
            time.sleep(min(2 * (a + 1), 5) if chat_fn is chat else 0)
    raise RuntimeError(f"ollama error: {last}")


def run_one(model, mode, evals, system, index, tools_text, outdir, chat_fn=chat, log=print):
    base = f"{safe(model)}_{mode}"
    ans_path = os.path.join(outdir, f"answers_{base}.jsonl")
    met_path = os.path.join(outdir, f"metrics_{base}.jsonl")
    done = {r["id"] for r in read_jsonl(ans_path)}
    failed = 0
    for n, ev in enumerate(evals, 1):
        if ev["id"] in done:
            continue
        msgs = build_messages(mode, ev["question"], system, index, tools_text)
        try:
            resp = ask(model, msgs, chat_fn=chat_fn)
        except RuntimeError as e:
            log(f"  {ev['id']}: {e} (skipped, will retry on next run)")
            failed += 1
            continue
        ans = (resp.get("message") or {}).get("content", "")
        with open(ans_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": ev["id"], "answer": ans}, ensure_ascii=False) + "\n")
        met = {k: resp.get(k, 0) for k in ("load_duration", "prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration", "total_duration")}
        met["id"] = ev["id"]
        with open(met_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(met) + "\n")
        if n % 20 == 0:
            log(f"  {base}: {n}/{len(evals)}")
    return failed


def metrics_summary(path):
    rows = read_jsonl(path)
    if not rows:
        return {}
    # TTFT excludes model load (warm): prompt_eval_duration; first row often includes load.
    ttft = sorted(r["prompt_eval_duration"] / 1e6 for r in rows if r.get("prompt_eval_duration"))
    ev = sum(r["eval_count"] for r in rows)
    ed = sum(r["eval_duration"] for r in rows)
    pe = sum(r["prompt_eval_count"] for r in rows)
    pd = sum(r["prompt_eval_duration"] for r in rows)
    return {"n": len(rows),
            "ttft_ms_median": round(ttft[len(ttft) // 2], 1) if ttft else None,
            "ttft_ms_p90": round(ttft[int(len(ttft) * 0.9)], 1) if ttft else None,
            "gen_tok_per_s": round(ev / (ed / 1e9), 1) if ed else None,
            "prompt_tok_per_s": round(pe / (pd / 1e9), 1) if pd else None,
            "avg_prompt_tokens": round(pe / len(rows)), "avg_output_tokens": round(ev / len(rows))}


def score_file(eval_path, ans_path):
    """Call eval/score.py (`--json <file>` writes the full report) and return its report dict."""
    sc = os.path.join(ROOT, "eval", "score.py")
    out = ans_path.replace(".jsonl", ".score.json")
    p = subprocess.run([sys.executable, sc, "--eval", eval_path, "--answers", ans_path, "--json", out],
                       capture_output=True, text=True, cwd=ROOT)
    if p.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("score.py failed: " + (p.stderr or p.stdout)[-400:])
    with open(out) as f:
        d = json.load(f)
    os.remove(out)
    return d.get("report", d)


def fmt(v):
    return f"{v:.3f}" if isinstance(v, float) else str(v)


def write_report(results, outdir):
    L = ["# Baseline: untrained models on the Vyomi eval", "",
         "Ollama, temperature 0, seed 42, num_ctx 4096. A = system prompt only; B = + top-4 BM25 chunks; C = B + tool list.", ""]
    L += ["## Throughput (Apple silicon, Ollama/Metal; warm TTFT = prompt eval time)", "",
          "| model | mode | n | TTFT median ms | TTFT p90 ms | gen tok/s | prompt tok/s | avg prompt tok |", "|---|---|---|---|---|---|---|---|"]
    for key, r in results.items():
        m = r.get("metrics") or {}
        L.append(f"| {r['model']} | {r['mode']} | {m.get('n','')} | {m.get('ttft_ms_median','')} | {m.get('ttft_ms_p90','')} | {m.get('gen_tok_per_s','')} | {m.get('prompt_tok_per_s','')} | {m.get('avg_prompt_tokens','')} |")
    L.append("")
    scored = {k: r for k, r in results.items() if r.get("score")}
    if scored:
        cats = sorted({c for r in scored.values() for c in r["score"].get("per_category", {})})
        def cell(v):
            return fmt(v["mean"] if isinstance(v, dict) and "mean" in v else (v.get("score") if isinstance(v, dict) and "score" in v else v)) if v is not None else ""
        L += ["## Scores (0..1, from eval/score.py)", "", "| model | mode | overall | " + " | ".join(cats) + " |", "|---|---|---|" + "---|" * len(cats)]
        for r in scored.values():
            pc = r["score"].get("per_category", {})
            L.append(f"| {r['model']} | {r['mode']} | {cell(r['score'].get('overall'))} | " + " | ".join(cell(pc.get(c)) for c in cats) + " |")
        L.append("")
    else:
        L += ["## Scores", "", "Not scored (eval/score.py or eval/eval.jsonl was not available).", ""]
    L += ["## Browser 1.5B vs 3B", "", "See notes appended by the lead; derive from the tables above: if mode B closes most of the gap on 3B but not 1.5B, "
          "fine-tuning must lift 1.5B; compare gen tok/s (3B roughly half of 1.5B on the same hardware) against the WebGPU latency budget.", ""]
    with open(os.path.join(outdir, "REPORT.md"), "w") as f:
        f.write("\n".join(L))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", default=os.path.join(ROOT, "eval", "eval.jsonl"))
    ap.add_argument("--models", default=",".join(DEFAULT_MODELS))
    ap.add_argument("--modes", default="A,B,C")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-score", action="store_true")
    ap.add_argument("--outdir", default=HERE)
    a = ap.parse_args(argv)
    evals = read_jsonl(a.eval)
    if a.limit:
        evals = evals[:a.limit]
    system = open(os.path.join(ROOT, "data", "system_prompt.txt"), encoding="utf-8").read().strip()
    tp = os.path.join(ROOT, "data", "tools.json")
    tools_text = json.dumps([{k: t[k] for k in ("name", "description", "parameters", "mutating") if k in t} for t in json.load(open(tp))]) if os.path.exists(tp) else ""
    index = retrieve.load_index()
    can_score = not a.no_score and os.path.exists(os.path.join(ROOT, "eval", "score.py"))
    results = {}
    for model in a.models.split(","):
        for mode in a.modes.split(","):
            print(f"== {model} mode {mode}", flush=True)
            run_one(model, mode, evals, system, index, tools_text, a.outdir)
            base = f"{safe(model)}_{mode}"
            r = {"model": model, "mode": mode, "metrics": metrics_summary(os.path.join(a.outdir, f"metrics_{base}.jsonl"))}
            if can_score:
                try:
                    r["score"] = score_file(a.eval, os.path.join(a.outdir, f"answers_{base}.jsonl"))
                except RuntimeError as e:
                    r["score_error"] = str(e)
            results[base] = r
            with open(os.path.join(a.outdir, "results.json"), "w") as f:
                json.dump(results, f, indent=1)
    write_report(results, a.outdir)


if __name__ == "__main__":
    main()
