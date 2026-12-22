"""Render eval questions from the GEN-QA held-out keys (data/qa_heldout_keys.json).

The keys name WHAT is held out (a capability, an API operation, a compose image ...). The question wording and the expected facts are written
here, independently of gen/gen_qa.py: facts are short literal chunks lifted from the cited source file, never the generator's own answer text.
Every candidate is dropped unless its facts are literally present in the source (checked by the caller as well).
"""
import gzip, hashlib, json, os, re

import score


def _h(s):
    return int(hashlib.sha1(s.encode()).hexdigest()[:12], 16)

def _clean_ok(chunk):
    return bool(chunk) and all(32 <= ord(c) < 127 for c in chunk) and '"' not in chunk and "\\" not in chunk

def _chunk(text, lo=22, hi=70):
    """First clause of a sentence, 22-70 chars, cut at a word boundary."""
    t = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.;:])\s+|\s+—\s+|\s+-\s+", t)
    seg = parts[0]
    k = 1
    while len(seg) < lo and k < len(parts):
        seg += " " + parts[k]; k += 1
    if len(seg) > hi:
        seg = seg[:hi].rsplit(" ", 1)[0]
    return seg.strip(" ,;:.")

CAP_Q = [
 "I'm evaluating {t} on {cn} in Vyomi. What should I know before relying on it?",
 "How faithfully does Vyomi model {t}? Any gotchas I should plan around?",
 "Quick one on {t}: does anything behave differently from the real {cn}?",
 "Walk me through the limits of {t} in the simulator.",
 "my test depends on {t}. Will Vyomi act like production for that?",
 "Is {t} fully covered in Vyomi, or are there caveats?",
]
API_Q = [
 "What does {op} do in the {cn} {svc} API on Vyomi?",
 "I spotted {op} in the {svc} docs. What is it for?",
 "Can you explain {op} ({cn}, {svc}) in one go?",
 "{op} - what's that operation about?",
]
CURL_Q = [
 "What raw HTTP path do I hit on the simulator for {op}?",
 "If I skip the SDK and call {op} directly with curl, which URL path is that?",
 "Which request path does {op} map to in the {cn} {svc} docs?",
]
CLI_Q = [
 "How would I run {op} from the command line against Vyomi?",
 "Give me the CLI form of {op} for the simulator endpoint.",
 "I want to try {op} with the {cn} command line tool. What do I type?",
]
CN = {"aws": "AWS", "gcp": "Google Cloud", "azure": "Azure", "any": "Vyomi"}

def _pick(lst, key):
    return lst[_h(key) % len(lst)]

class Keyed:
    def __init__(self, root, keys):
        self.root = root
        self.keys = keys
        self._gz = None
        self._cache = {}

    def src_text(self, src):
        path = src.split("#")[0]
        if path.endswith(".gz"):
            if self._gz is None:
                self._gz = gzip.open(os.path.join(self.root, path)).read().decode("utf-8")
            return self._gz
        if path not in self._cache:
            with open(os.path.join(self.root, path), encoding="utf-8", errors="replace") as fh:
                self._cache[path] = fh.read()
        return self._cache[path]

    def grounded(self, src, chunk):
        path = src.split("#")[0]
        if ("n", path) not in self._cache:
            self._cache[("n", path)] = score.norm(self.src_text(src))
        return score.norm(chunk) in self._cache[("n", path)]

    def candidates(self):
        """-> {category: {cloud: [(sortkey, cloud, question, facts, source)]}}"""
        out = {}
        for k in sorted(self.keys, key=lambda x: x["key"]):
            r = self.render(k)
            if r:
                cat, cloud, q, facts, src = r
                out.setdefault(cat, {}).setdefault(cloud, []).append((_h(k["key"]), cloud, q, facts, src, k["key"]))
        for cat in out:
            for c in out[cat]:
                out[cat][c].sort()
        return out

    def render(self, k):
        p = k["key"].split(":")
        cloud, kind, src = k["cloud"], p[1], k["source"]
        key = k["key"]
        if kind == "cap" and k["category"] == "feature":
            fpath, cid = src.split("#")
            d = json.loads(self.src_text(fpath))
            e = d.get(cid)
            if not e or not e.get("limitations"):
                return None
            title = e["title"]
            if len(title) > 90 or not title.isascii():
                return None
            ch = _chunk(e["limitations"][0])
            if len(ch) < 22 or not _clean_ok(ch) or not self.grounded(src, ch):
                return None
            return ("feature", cloud, _pick(CAP_Q, key).format(t=title, cn=CN[cloud]), [ch], src)
        if kind == "op" and src.endswith(tuple("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")) and src.startswith("cmd/vyomi/mcp_docs.json.gz#"):
            op, sub = p[-2], p[-1]
            svc = p[2]
            if cloud == "azure":
                op = "%s on %s" % (p[-2], p[3])
            if sub == "api" and k["category"] == "api" and cloud != "azure":
                desc = k["facts"][1] if len(k["facts"]) > 1 else ""
                ch = _chunk(desc)
                if len(ch) < 22 or not _clean_ok(ch) or not self.grounded(src, ch):
                    return None
                return ("api", cloud, _pick(API_Q, key).format(op=op, cn=CN[cloud], svc=svc), [ch], src)
            if sub == "curl" and k["category"] == "api" and cloud == "azure":
                f1 = k["facts"][1] if len(k["facts"]) > 1 else ""
                if f1.startswith("api-version=") and self.grounded(src, f1[len("api-version="):]):
                    return ("api", cloud, "Which api-version do I send for %s (%s) on the simulator?" % (p[3], p[-2]), [f1[len("api-version="):]], src)
                return None
            if sub == "curl" and k["category"] == "api":
                path = k["facts"][1] if len(k["facts"]) > 1 else ""
                if not _clean_ok(path) or not path.startswith("/") or not self.grounded(src, path):
                    return None
                return ("api", cloud, _pick(CURL_Q, key).format(op=op, cn=CN[cloud], svc=svc), [path], src)
            if sub == "cli" and k["category"] == "howto":
                frag = k["facts"][1] if len(k["facts"]) > 1 else ""
                frag = re.split(r"\s-", frag)[0].strip()
                if len(frag) < 8 or not _clean_ok(frag) or not self.grounded(src, frag):
                    return None
                cli = {"aws": "AWS CLI", "gcp": "gcloud", "azure": "Azure CLI"}[cloud]
                return ("howto", cloud, _pick(CLI_Q, key).format(op=op, cn=cli), [frag], src)
            return None
        if kind == "registry" and p[2] == "rel":
            fpath = "services/registry.json"
            fa = k["facts"]
            if len(fa) == 2 and re.fullmatch(r"\d+\.\d+\.\d+", fa[1]) and self.grounded(fpath, fa[1]):
                return ("feature", cloud, "Since which Vyomi release does the %s %s simulation exist?" % (CN[cloud], fa[0]), [fa[1]], src)
            return None
        if kind == "compose" and p[2] == "image":
            img = k["facts"][1]
            return ("config", "any", "What image does the %s container use in the appliance compose file?" % k["facts"][0], [img], src) if self.grounded("docker-compose.appliance.yml", img) else None
        if kind == "mx" and p[2] == "env" and len(p) > 3:
            m = re.search(r"set (\S+) to (\S+?)\.(?:\s|$)", k["context_answer"])
            if m and m.group(1) == p[3] and _clean_ok(m.group(2)) and self.grounded("cmd/vyomi/mcp_matrix.json", m.group(2)):
                return ("config", cloud, "Which value should %s have when I use the Vyomi %s simulator?" % (p[3], CN[cloud]), [m.group(2)], src)
        return None
