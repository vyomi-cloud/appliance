#!/usr/bin/env python3
"""Merge qa/tool_calls/refuse JSONL into train.jsonl + valid.jsonl (stdlib only, deterministic).

Output records: {"id","kind","cloud","messages":[{"role","content"},...]}
Split: sha256(id) bucket, ~5% to valid. Mixing: per-kind weight (<1 subsamples, >1 repeats, train only).
Leak guard: records whose user text is a near-duplicate of any eval question are dropped (and counted).
"""
import argparse, hashlib, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # tools/agent-slm
KIND_FILES = {"qa": "qa.jsonl", "tool": "tool_calls.jsonl", "refuse": "refuse.jsonl"}
ROLES = {"system", "user", "assistant", "tool"}


def bucket(key, mod=10000):
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:12], 16) % mod


def norm_tokens(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def shingles(text, n=3):
    t = norm_tokens(text)
    if len(t) <= n:
        return {" ".join(t)} if t else set()
    return {" ".join(t[i:i + n]) for i in range(len(t) - n + 1)}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def user_text(rec):
    return "\n".join(m.get("content", "") for m in rec.get("messages", []) if m.get("role") == "user")


def load_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise SystemExit("%s:%d invalid JSON: %s" % (path, n, e))
    return out


def validate(rec, kind):
    for k in ("id", "messages"):
        if k not in rec:
            return "missing " + k
    msgs = rec["messages"]
    if not isinstance(msgs, list) or len(msgs) < 2:
        return "messages too short"
    for m in msgs:
        if m.get("role") not in ROLES or not isinstance(m.get("content"), str):
            return "bad message"
    if msgs[-1]["role"] != "assistant":
        return "last message must be assistant"
    return None


def load_eval_questions(path):
    if not path or not os.path.exists(path):
        return []
    return [r.get("question", "") for r in load_jsonl(path) if r.get("question")]


def is_leak(text, evals, thr):
    nt = " ".join(norm_tokens(text))
    sh = shingles(text)
    for q in evals:
        nq = " ".join(norm_tokens(q))
        if nq and (nq == nt or nq in nt):
            return True
        if jaccard(sh, shingles(q)) >= thr:
            return True
    return False


def parse_weights(s):
    w = {"qa": 1.0, "tool": 1.0, "refuse": 1.0}
    for part in filter(None, (s or "").split(",")):
        k, v = part.split("=")
        if k.strip() not in w:
            raise SystemExit("unknown kind in --weights: " + k)
        w[k.strip()] = float(v)
    return w


def prepare(data_dir, eval_path, out_dir, weights, valid_frac=0.05, seed=1337, leak_threshold=0.7, write=True):
    evals = [(q) for q in load_eval_questions(eval_path)]
    eval_sh = evals  # raw strings; shingled on demand
    stats = {"read": {}, "invalid": 0, "leaked": 0, "train": {}, "valid": {}, "eval_questions": len(evals)}
    train, valid, seen = [], [], set()
    for kind, fn in KIND_FILES.items():
        p = os.path.join(data_dir, fn)
        if not os.path.exists(p):
            stats["read"][kind] = 0
            continue
        recs = load_jsonl(p)
        stats["read"][kind] = len(recs)
        for rec in recs:
            if validate(rec, kind) or rec["id"] in seen:
                stats["invalid"] += 1
                continue
            seen.add(rec["id"])
            if eval_sh and is_leak(user_text(rec), eval_sh, leak_threshold):
                stats["leaked"] += 1
                continue
            w = weights.get(kind, 1.0)
            out = {"id": rec["id"], "kind": rec.get("kind", kind), "cloud": rec.get("cloud", "any"),
                   "messages": [{"role": m["role"], "content": m["content"]} for m in rec["messages"]]}
            is_valid = bucket("split:%d:%s" % (seed, rec["id"])) < int(valid_frac * 10000)
            if is_valid:
                valid.append(out)
                stats["valid"][kind] = stats["valid"].get(kind, 0) + 1
                continue
            # mixing (train only): whole part = repeats, fractional part = hash-selected extra copy
            whole, frac = int(w), w - int(w)
            copies = whole + (1 if frac and bucket("mix:%d:%s" % (seed, rec["id"])) < int(frac * 10000) else 0)
            for c in range(copies):
                r = dict(out)
                if c:
                    r["id"] = "%s#r%d" % (rec["id"], c)
                train.append(r)
            stats["train"][kind] = stats["train"].get(kind, 0) + copies
    train.sort(key=lambda r: bucket("order:%d:%s" % (seed, r["id"])))
    valid.sort(key=lambda r: r["id"])
    if write:
        os.makedirs(out_dir, exist_ok=True)
        for name, rows in (("train.jsonl", train), ("valid.jsonl", valid)):
            with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    stats["n_train"], stats["n_valid"] = len(train), len(valid)
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data-dir", default=os.path.join(ROOT, "data"))
    ap.add_argument("--eval", default=os.path.join(ROOT, "eval", "eval.jsonl"))
    ap.add_argument("--out-dir", default=os.path.join(HERE, "out"))
    ap.add_argument("--weights", default="qa=1,tool=1,refuse=1", help="e.g. qa=1,tool=2,refuse=1.5")
    ap.add_argument("--valid-frac", type=float, default=0.05)
    ap.add_argument("--seed", type=int, default=1337)
    ap.add_argument("--leak-threshold", type=float, default=0.7, help="3-gram Jaccard at/above which a record is a near-duplicate")
    ap.add_argument("--fail-on-leak", action="store_true", help="exit 3 if any record was dropped as a leak")
    a = ap.parse_args(argv)
    st = prepare(a.data_dir, a.eval, a.out_dir, parse_weights(a.weights), a.valid_frac, a.seed, a.leak_threshold)
    print(json.dumps(st, indent=2, sort_keys=True))
    if st["n_train"] == 0:
        print("ERROR: no training records", file=sys.stderr)
        return 2
    if a.fail_on_leak and st["leaked"]:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
