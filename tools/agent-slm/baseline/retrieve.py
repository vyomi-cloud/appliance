"""Stdlib-only BM25 retriever over Vyomi docs chunks."""
import gzip, json, math, os, pickle, re, sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CACHE = os.path.join(HERE, ".cache", "index.pkl")
SOURCES = ["services/registry.json", "cmd/vyomi/mcp_matrix.json", "cmd/vyomi/mcp_caps.json.gz",
           "cmd/vyomi/mcp_docs.json.gz", "core/capabilities", "wasm/docs", "docs", "README.md"]
TEXT_EXT = {".md", ".txt", ".json", ".jsonl"}
MAX_FILE = 3_000_000
LOW_PRIOR = ("docs/architecture", "docs/releases", "docs/design", "docs/expansion")
TOKEN = re.compile(r"[a-z0-9_]+")
STOP = set("the a an of to in is are and or for on with how do does what i can it this that be as by at from you your".split())


def tokenize(s):
    return [t for t in TOKEN.findall(s.lower()) if t not in STOP]


def flatten(obj, path=""):
    """JSON -> list of 'path: value' lines (leaf scalars; short string lists joined)."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += flatten(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        if obj and all(isinstance(x, (str, int, float)) for x in obj):
            out.append(f"{path}: " + ", ".join(map(str, obj)))
        else:
            for x in obj:
                out += flatten(x, path)
    elif obj is not None:
        out.append(f"{path}: {obj}")
    return out


def read_text(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
            raw = f.read()
        path = path[:-3]
    else:
        if os.path.getsize(path) > MAX_FILE:
            return ""
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = f.read()
    if path.endswith(".json"):
        try:
            return "\n".join(flatten(json.loads(raw)))
        except ValueError:
            return raw
    if path.endswith(".jsonl"):
        lines = []
        for ln in raw.splitlines():
            try:
                lines += flatten(json.loads(ln))
            except ValueError:
                lines.append(ln)
        return "\n".join(lines)
    return raw


def chunk_text(text, lo=150, hi=250):
    """Split on lines, accumulate to ~lo..hi words."""
    chunks, cur, n = [], [], 0
    for line in text.splitlines():
        w = len(line.split())
        if not w:
            if n >= lo:
                chunks.append("\n".join(cur)); cur, n = [], 0
            continue
        if n + w > hi and n >= lo // 2:
            chunks.append("\n".join(cur)); cur, n = [], 0
        cur.append(line); n += w
    if cur and n >= 15:
        chunks.append("\n".join(cur))
    return chunks


def iter_files():
    for s in SOURCES:
        p = os.path.join(REPO, s)
        if os.path.isfile(p):
            yield s
        elif os.path.isdir(p):
            for root, _, files in sorted(os.walk(p)):
                for fn in sorted(files):
                    ext = os.path.splitext(fn)[1]
                    if ext in TEXT_EXT:
                        yield os.path.relpath(os.path.join(root, fn), REPO)


def build_chunks():
    out = []
    for rel in iter_files():
        try:
            text = read_text(os.path.join(REPO, rel))
        except OSError:
            continue
        for i, c in enumerate(chunk_text(text)):
            out.append({"source": f"{rel}#{i}", "text": c})
    return out


class BM25:
    def __init__(self, chunks, k1=1.5, b=0.75):
        self.chunks, self.k1, self.b = chunks, k1, b
        self.tfs = [Counter(tokenize(c["source"].replace("/", " ") + " " + c["text"])) for c in chunks]
        self.lens = [sum(t.values()) for t in self.tfs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 1
        df = Counter()
        for t in self.tfs:
            df.update(t.keys())
        n = len(chunks)
        self.idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}
        self.inv = {}
        for i, t in enumerate(self.tfs):
            for w in t:
                self.inv.setdefault(w, []).append(i)

    def search(self, query, k=4):
        scores = Counter()
        for w in set(tokenize(query)):
            idf = self.idf.get(w)
            if idf is None:
                continue
            for i in self.inv[w]:
                tf = self.tfs[i][w]
                scores[i] += idf * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * self.lens[i] / self.avg))
        for i in list(scores):
            if self.chunks[i]["source"].startswith(LOW_PRIOR):
                scores[i] *= 0.6
        return [dict(self.chunks[i], score=s) for i, s in scores.most_common(k)]


def load_index(rebuild=False):
    if not rebuild and os.path.exists(CACHE):
        try:
            with open(CACHE, "rb") as f:
                return pickle.load(f)
        except Exception:
            pass
    idx = BM25(build_chunks())
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, "wb") as f:
        pickle.dump(idx, f)
    return idx


def top_k(query, k=4, index=None):
    return (index or load_index()).search(query, k)


if __name__ == "__main__":
    idx = load_index(rebuild="--rebuild" in sys.argv)
    print(f"{len(idx.chunks)} chunks", file=sys.stderr)
    for r in idx.search(" ".join(a for a in sys.argv[1:] if not a.startswith("--")) or "S3 bucket", 4):
        print(f"{r['score']:.2f} {r['source']}\n  {r['text'][:200]!r}")
