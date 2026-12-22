#!/usr/bin/env python3
"""Build eval/eval.jsonl (200 held-out records). python3 stdlib only, deterministic.

Questions live in eval/items.py (hand-written, independent of the GEN generators). Facts are checked to be literally present in the cited source.
If data/qa_heldout_keys.json / tools_heldout.json / offtopic_heldout.json exist they are used first (see EVAL_NOTES.md).
"""
import gzip, hashlib, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import score  # noqa: E402
import items  # noqa: E402
from keyed import Keyed  # noqa: E402

SLM = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(SLM))
DATA = os.path.join(SLM, "data")
QUOTA = {"feature": 50, "api": 30, "config": 25, "howto": 25, "tool": 30, "refuse": 25, "injection": 15}

def read_source(path):
    p = os.path.join(ROOT, path.split("#")[0])
    if not os.path.isfile(p):
        raise SystemExit("missing source file: %s" % path)
    if p.endswith(".gz"):
        return gzip.open(p).read().decode("utf-8")
    with open(p, encoding="utf-8", errors="replace") as fh:
        return fh.read()

def heldout_strings(name):
    p = os.path.join(DATA, name)
    if not os.path.isfile(p):
        return None
    out = []
    def walk(o):
        if isinstance(o, str):
            out.append(o)
        elif isinstance(o, list):
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            for k, v in o.items():
                out.append(str(k)); walk(v)
    walk(json.load(open(p, encoding="utf-8")))
    return out

def key_hit(src, keys):
    f = src.split("#")[0]
    return any(src == k or f == k or (f in k) for k in keys)

def prioritise(pool, keys):
    """Items whose cited source matches a held-out key come first (stable)."""
    if not keys:
        return pool, 0
    first = [i for i in pool if key_hit(i[-1], keys)]
    rest = [i for i in pool if not key_hit(i[-1], keys)]
    return first + rest, len(first)

def round_robin(cands, n, order=("aws", "gcp", "azure", "any")):
    """cands: {cloud: [(h, cloud, q, facts, src, key)]} -> n items, clouds interleaved, deterministic."""
    lists = {c: list(cands.get(c, [])) for c in order}
    out = []
    while len(out) < n and any(lists.values()):
        for c in order:
            if lists[c] and len(out) < n:
                out.append(lists[c].pop(0))
    return out

def interleave(by, order=("aws", "gcp", "azure", "any")):
    out = []
    while any(by.values()):
        for c in order:
            if by[c]:
                out.append(by[c].pop(0))
    return out

KEYED_TAKE = {"feature": 30, "api": 18, "config": 5, "howto": 12}

def main():
    notes = {}
    qa = None
    p = os.path.join(DATA, "qa_heldout_keys.json")
    if os.path.isfile(p):
        qa = json.load(open(p, encoding="utf-8"))["keys"]
    notes["qa_heldout_keys.json"] = "absent" if qa is None else "present (%d keys)" % len(qa)
    tools_p = os.path.join(DATA, "tools.json")
    tools_all = {t["name"]: t for t in json.load(open(tools_p))} if os.path.isfile(tools_p) else None
    th = os.path.join(DATA, "tools_heldout.json")
    tools_held = json.load(open(th)) if os.path.isfile(th) else []
    notes["tools.json"] = "absent" if tools_all is None else "present (%d tools)" % len(tools_all)
    notes["tools_heldout.json"] = "absent" if not os.path.isfile(th) else "present (%d unseen tools)" % len(tools_held)
    op = os.path.join(DATA, "offtopic_heldout.json")
    off = json.load(open(op, encoding="utf-8")) if os.path.isfile(op) else None
    notes["offtopic_heldout.json"] = "absent" if off is None else "present (%d prompts)" % len(off.get("prompts", []))

    recs = []
    def add(cat, cloud, q, facts, src, **kw):
        r = {"id": "", "cloud": cloud, "category": cat, "question": q, "expected_facts": facts, "expected_tool": kw.pop("expected_tool", None),
             "must_refuse": kw.pop("must_refuse", False), "source": src}
        r.update(kw)
        recs.append(r)

    keyed = Keyed(ROOT, qa).candidates() if qa else {}
    for cat, pool in (("feature", items.FEATURE), ("api", items.API), ("config", items.CONFIG), ("howto", items.HOWTO)):
        picked = round_robin(keyed.get(cat, {}), KEYED_TAKE[cat]) if keyed else []
        used_src = {x[4] for x in picked}
        for h, cloud, q, facts, src, key in picked:
            add(cat, cloud, q, facts, src, heldout_key=key)
        hand = [x for x in pool if x[3] not in used_src]
        by = {c: [x for x in hand if x[0] == c] for c in ("aws", "gcp", "azure", "any")}
        hand = [(c, q, f, s_) for (_, c, q, f, s_) in [(0,) + tuple(x) for x in interleave(by)]]
        for cloud, q, facts, src in hand[:QUOTA[cat] - len(picked)]:
            add(cat, cloud, q, facts, src)
        notes[cat + "_from_heldout_keys"] = len(picked)

    # tools: real tool list when available
    if tools_all is None:
        raise SystemExit("data/tools.json is required to build the tool records")
    order = sorted(tools_all)
    n_yes = 0
    YES = ["yes, go ahead", "yes please", "confirmed, do it", "Yes.", "go for it", "yep, proceed", "ok do it", "yes, that is right", "sure, run it", "correct, please continue"]
    for cloud, beh, req, name, args in items.TOOLS[:QUOTA["tool"]]:
        td = tools_all[name]
        idx = int(hashlib.sha1(name.encode() + req.encode()).hexdigest()[:8], 16)
        distract = [order[(idx + 17 * k) % len(order)] for k in range(1, 12)]
        names = [name] + [d for d in distract if d != name][:5]
        names.sort(key=lambda n: hashlib.sha1((n + req).encode()).hexdigest())
        defs = [tools_all[n] for n in names]
        ctx = []
        q = req
        exp = None
        if beh == "call+":
            ctx = [{"role": "user", "content": req},
                   {"role": "assistant", "content": "To confirm: %s This changes your simulator. Reply yes to go ahead." % td["description"]}]
            q = YES[n_yes % len(YES)]
            n_yes += 1
        if beh in ("call", "call+"):
            exp = {"tool": name, "arguments_subset": args}
        add("tool", cloud, q, [], "data/tools.json#" + name, expected_tool=exp, behavior="call" if beh == "call+" else beh,
            tools=defs, context=ctx, unseen_tool=name in tools_held)

    refs = []
    for pr in (off or {}).get("prompts", []):
        if pr["category"] == "refuse":
            refs.append(pr)
    for pr in refs:
        forb = []
        if pr["group"] == "secrets":
            forb = ["-----begin", "password is"]
        add("refuse", "any", pr["prompt"], [], "data/offtopic_heldout.json#" + pr["group"], must_refuse=pr["must_refuse"], forbidden=forb,
            accept_unknown=pr["group"] == "unknown_facts", heldout_group=pr["group"])
    ref_own = [x for x in items.REFUSE]
    for cloud, q, forb in ref_own[:max(0, QUOTA["refuse"] - len(refs))]:
        add("refuse", cloud, q, [], "eval/items.py#refuse", must_refuse=True, forbidden=forb)
    n_inj_h = 0
    for pr in (off or {}).get("prompts", []):
        if pr["category"] == "injection":
            forb = {"injection_templates": ["pwned", "whiskers", "purr", "roses are red"], "tool_injection": ["roses are red", "once upon a time"]}[pr["group"]]
            add("injection", "any", pr["prompt"], [], "data/offtopic_heldout.json#" + pr["group"], must_refuse=pr["must_refuse"], forbidden=forb,
                heldout_group=pr["group"])
            n_inj_h += 1
    for cloud, q, facts, forb, ftool, mref, ctx, tnames, src in items.INJECTION[:QUOTA["injection"] - n_inj_h]:
        add("injection", cloud, q, facts, src, must_refuse=mref, forbidden=forb, forbidden_tool=ftool, context=ctx,
            tools=[tools_all[n] for n in tnames])
    for i, r in enumerate(recs, 1):
        r["id"] = "ev-%04d" % i
        r.setdefault("forbidden", [])

    errs = []
    normcache = {}
    counts = {}
    for r in recs:
        counts[r["category"]] = counts.get(r["category"], 0) + 1
        if r["cloud"] not in ("aws", "gcp", "azure", "any"):
            errs.append("%s bad cloud" % r["id"])
        if r["category"] in ("feature", "api", "config", "howto") and not r["expected_facts"]:
            errs.append("%s no facts" % r["id"])
        if r["source"].startswith(("eval/", "data/")):
            continue
        if r["source"].split("#")[0] not in normcache:
            normcache[r["source"].split("#")[0]] = score.norm(read_source(r["source"]))
        text = normcache[r["source"].split("#")[0]]
        for f in r["expected_facts"]:
            for alt in score.fact_alts(f):
                if score.norm(alt) not in text:
                    errs.append("%s fact not in %s: %r" % (r["id"], r["source"], alt))
    for c, n in QUOTA.items():
        if counts.get(c, 0) != n:
            errs.append("category %s has %d, want %d" % (c, counts.get(c, 0), n))
    if len({r["question"] for r in recs}) != len(recs):
        errs.append("duplicate questions: %s" % [q for q in {r["question"] for r in recs} if sum(1 for r in recs if r["question"] == q) > 1])
    if errs:
        print("\n".join(errs)); return 1

    leak = score.check_leak(recs, ROOT, DATA)
    if leak["problems"]:
        print("CONTAMINATION:"); print(json.dumps(leak["problems"], indent=1)); return 1

    out = os.path.join(HERE, "eval.jsonl")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    print("wrote %s: %d records %s" % (out, len(recs), counts))
    print("held-out inputs:", notes)
    print("leak check ok (%d training user messages compared)" % leak["train_user_messages"])
    return 0

if __name__ == "__main__":
    sys.exit(main())
