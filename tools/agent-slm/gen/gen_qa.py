#!/usr/bin/env python3
"""GEN-QA: deterministic Vyomi question/answer training records, extracted from repo sources.

python3 stdlib only, no network, no randomness (hash-based selection only).
Run:  python3 gen/gen_qa.py            (from tools/agent-slm; writes data/qa.jsonl, data/sources.json,
                                         data/qa_heldout_keys.json)
Every record: {"id","kind":"qa","cloud","messages":[system,user,assistant],"source","facts",
               "category","key"}.  `category` and `key` are extra fields (key = fact key, used for the
hold-out split).  Every fact string appears in the answer AND in the text of the cited source file.
"""
import ast
import glob
import gzip
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(TOOL, "..", ".."))
DATA = os.path.join(TOOL, "data")

CLOUD_NAME = {"aws": "AWS", "gcp": "Google Cloud", "azure": "Azure", "any": "Vyomi"}
OPS_PER_CLOUD = 300  # sampled API operations per cloud (deterministic by hash)
HOLDOUT_MOD = 10     # 1 in 10 fact keys reserved
SYSTEM = open(os.path.join(DATA, "system_prompt.txt"), encoding="utf-8").read().strip()

_TEXT = {}
_RAW = {}


def src_text(rel):
    """Text of a repo-relative source file (gzip transparently decompressed)."""
    if rel not in _TEXT:
        p = os.path.join(REPO, rel)
        raw = open(p, "rb").read()
        if rel.endswith(".gz"):
            raw = gzip.decompress(raw)
        txt = raw.decode("utf-8")
        _RAW[rel] = txt
        if rel.endswith((".json", ".json.gz")):
            # raw text plus the unicode-decoded rendering (so "\\u2014" strings match their characters)
            try:
                txt += "\n" + json.dumps(json.loads(txt), ensure_ascii=False)
            except ValueError:
                pass
        _TEXT[rel] = txt
    return _TEXT[rel]


def sha256_file(rel):
    return hashlib.sha256(open(os.path.join(REPO, rel), "rb").read()).hexdigest()


def hnum(s, salt=""):
    return int(hashlib.sha256((salt + s).encode()).hexdigest()[:12], 16)


def is_heldout(key):
    return hnum(key) % HOLDOUT_MOD == 0


def jload(rel):
    src_text(rel)
    return json.loads(_RAW[rel])


# ---------------------------------------------------------------- collection
ENTRIES = []   # (key, cloud, category, source, facts, questions, answer)
STATS = {"dropped_ungrounded": 0}


def add(key, cloud, cat, source, facts, questions, answer):
    answer = answer.strip()
    facts = [f for f in dict.fromkeys(facts) if f]
    if not facts or not answer or not questions:
        return
    text = src_text(source.split("#")[0])
    for f in facts:
        if f not in answer or f not in text:
            STATS["dropped_ungrounded"] += 1
            return
    ENTRIES.append((key, cloud, cat, source, facts, list(questions), answer))


def pick(lst, key, n):
    """n deterministic items from lst (all if len<=n)."""
    if len(lst) <= n:
        return list(lst)
    start = hnum(key, "pick") % len(lst)
    return [lst[(start + i) % len(lst)] for i in range(n)]


def trunc(s, n):
    s = s.strip()
    if len(s) <= n:
        return s
    cut = s[:n]
    m = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[: m + 1] if m > n // 2 else cut.rsplit(" ", 1)[0]).strip()


def lead(s, n=70):
    """Short leading phrase of s (word boundary) for use as a fact."""
    s = s.strip()
    if len(s) <= n:
        return s
    return s[:n].rsplit(" ", 1)[0]


# ------------------------------------------------------------------ registry
def gen_registry():
    src = "services/registry.json"
    reg = jload(src)["services"]
    for cloud in ("aws", "gcp", "azure"):
        cn = CLOUD_NAME[cloud]
        svcs = sorted([s for s in reg if s["cloud"] == cloud and s.get("status") == "released"],
                      key=lambda s: s["key"])
        names = [s["name"] for s in svcs]
        for i in range(0, len(names), 8):
            chunk = names[i:i + 8]
            add(f"{cloud}:registry:chunk:{i // 8}", cloud, "feature", src + "#services", chunk[:6],
                [f"Name some {cn} services that Vyomi simulates.",
                 f"Which {cn} services can I use in Vyomi?",
                 f"List {cn} services supported by the Vyomi simulator."],
                f"Vyomi simulates these {cn} services (among others): " + ", ".join(chunk) + ".")
        for s in svcs:
            nm, k, rel = s["name"], s["key"], s.get("released_in", "")
            add(f"{cloud}:registry:svc:{k}", cloud, "feature", f"{src}#{k}", [nm, k],
                [f"Does Vyomi support {nm} on {cn}?",
                 f"Is {nm} available in the Vyomi {cn} simulator?",
                 f"What is the Vyomi service key for {cn} {nm}?"],
                f"Yes. {nm} is a released {cn} service in Vyomi, with service key '{k}'.")
            if rel:
                shown = ("version " + rel[2:] + " or earlier") if rel.startswith("<=") else "version " + rel
                add(f"{cloud}:registry:rel:{k}", cloud, "feature", f"{src}#{k}", [nm, rel],
                    [f"Which Vyomi version released {cn} {nm}?",
                     f"When did {nm} ({cn}) ship in Vyomi?"],
                    f"{nm} on {cn} is listed in the Vyomi service registry as released_in '{rel}' ({shown}).")


# -------------------------------------------------------------------- matrix
LEVEL_WORD = {"full": "fully supported", "limited": "supported with documented limits"}


def gen_matrix():
    src = "cmd/vyomi/mcp_matrix.json"
    m = jload(src)
    dflt = m["defaults"]
    sim = f"http://{dflt['host']}:{dflt['sim_port']}"
    for cloud in ("aws", "gcp", "azure"):
        cn = CLOUD_NAME[cloud]
        c = m["clouds"][cloud]
        for s in c["services"] + c["v4_services"]:
            sid, nm = s["id"], s.get("name", s["id"])
            if s.get("summary"):
                add(f"{cloud}:mx:sum:{sid}", cloud, "feature", f"{src}#{cloud}.{sid}", [nm, s["summary"]],
                    [f"What can I do with {nm} on {cn} in Vyomi?",
                     f"Summarise Vyomi's {cn} {nm} support.",
                     f"What does the {nm} simulation cover in Vyomi {cn}?"],
                    f"{nm} on {cn}: {s['summary']}")
            if s.get("actions"):
                acts = s["actions"]
                add(f"{cloud}:mx:act:{sid}", cloud, "api", f"{src}#{cloud}.{sid}", acts[:4],
                    [f"Which {nm} API actions does Vyomi {cn} support?",
                     f"What {nm} operations work against the Vyomi simulator?"],
                    f"Vyomi {cn} {nm} supports these actions: " + ", ".join(acts) + ".")
            lv = s.get("levels")
            cnt = s.get("capabilities")
            if lv and cnt:
                add(f"{cloud}:mx:lvl:{sid}", cloud, "feature", f"{src}#{cloud}.{sid}",
                    [nm],
                    [f"How complete is {nm} on {cn} in Vyomi?",
                     f"Is {nm} full or limited on {cn} in Nano and the offline appliance?"],
                    f"{nm} on {cn} has {cnt} capabilities. Nano level: {lv.get('nano', 'n/a')}; "
                    f"offline appliance level: {lv.get('offline', 'n/a')}.")
        w = c["wiring"]
        envs = [e for e in w.get("env", []) if "AccountKey" not in str(e.get("value", ""))]
        if envs:
            names = [e["name"] for e in envs]
            lines = "\n".join(f"{e['name']}={str(e.get('value', '')).replace('{sim}', sim)}" for e in envs)
            add(f"{cloud}:mx:env", cloud, "config", f"{src}#{cloud}.wiring.env", names[:4],
                [f"Which environment variables point the {cn} SDKs and CLI at Vyomi?",
                 f"How do I configure my {cn} environment to talk to the Vyomi simulator?",
                 f"What env vars does Vyomi recommend for {cn}?"],
                f"Set these environment variables for {cn} (simulator at {sim}):\n```\n{lines}\n```")
            for e in envs:
                note = e.get("note", "")
                val = str(e.get("value", "")).replace("{sim}", sim)
                add(f"{cloud}:mx:env:{e['name']}", cloud, "config", f"{src}#{cloud}.wiring.env",
                    [e["name"]],
                    [f"What is {e['name']} used for with Vyomi {cn}?",
                     f"What value should I set {e['name']} to for the Vyomi simulator?"],
                    f"For Vyomi {cn}, set {e['name']}" + (f" to {val}" if val else " (empty)") + "."
                    + (f" {note}" if note else ""))
        for i, note in enumerate(w.get("notes", [])):
            add(f"{cloud}:mx:note:{i}", cloud, "config", f"{src}#{cloud}.wiring.notes", [lead(note, 60)],
                [f"Any {cn} gotchas when using SDKs with Vyomi?",
                 f"What should I know about using {cn} clients against Vyomi? (tip {i + 1})"],
                note)
        tf = w.get("terraform")
        if tf:
            add(f"{cloud}:mx:tf", cloud, "howto", f"{src}#{cloud}.wiring.terraform",
                [t for t in ("provider", "skip_credentials_validation", "storage_custom_endpoint",
                             "skip_provider_registration", "resource_provider_registrations", "metadata_host")
                 if t in tf][:2] or ["provider"],
                [f"How do I configure the Terraform {cn} provider for Vyomi?",
                 f"Show a Terraform provider block that targets the Vyomi {cn} simulator."],
                "Use a provider block like this:\n```\n" + tf.replace("{sim}", sim) + "\n```"
                + (" " + w["terraform_note"] if w.get("terraform_note") else ""))
        for lang, t in sorted(c["tools"].items()):
            helps = t.get("help", [])
            dep = t.get("dependency", "")
            facts = [t.get("tool", "")] + ([dep] if dep else [])
            body = f"To use {t.get('tool', lang)} with Vyomi {cn}, point it at {t.get('endpoint', sim)}."
            if dep:
                body += f" Dependency: {dep}."
            if t.get("notes"):
                body += " " + t["notes"]
            if helps:
                body += "\n" + "\n".join(h for h in helps[:6])
            add(f"{cloud}:mx:tool:{lang}", cloud, "howto", f"{src}#{cloud}.tools.{lang}", facts,
                [f"How do I use the {cn} {lang} tooling with Vyomi?",
                 f"How can I use {t.get('tool', lang)} against the Vyomi simulator?",
                 f"Which endpoint should {t.get('tool', lang)} use for Vyomi {cn}?"],
                body)
    for cn_, ports in sorted(m["host_ports"].items()):
        pl = ", ".join(ports)
        cloud = {"cloudlearn-elasticmq": "aws", "vyomi-dynamodb": "aws", "cloudlearn-firestore": "gcp",
                 "cloudlearn-pubsub": "gcp", "vyomi-gcs": "gcp", "vyomi-azurite": "azure"}.get(cn_, "any")
        add(f"any:mx:port:{cn_}", cloud, "config", f"{src}#host_ports", [cn_] + ports[:2],
            [f"Which host ports does the {cn_} container use in the Vyomi appliance?",
             f"What port is {cn_} published on?",
             f"How do I reach {cn_} from the host?"],
            f"The Vyomi appliance publishes {cn_} on host port mapping(s) {pl}.")
    for st in m["settings"]:
        nm = st["name"]
        d = st.get("doc", "")
        facts = [nm]
        add(f"any:mx:setting:{nm}", "any", "config", f"{src}#settings", facts,
            [f"What does {nm} configure in Vyomi?", f"Which setting controls: {lead(d, 60)}?"],
            f"{nm} (default {st.get('default')}): {trunc(d, 500)}")
    for h, hv in sorted(m["homes"].items()):
        add(f"any:mx:home:{h}", "any", "feature", f"{src}#homes.{h}", [lead(hv["about"], 40)],
            [f"How does the {h} home of Vyomi work?", f"What is Vyomi {h.capitalize()}?",
             f"Tell me about Vyomi {h}."],
            trunc(hv["about"], 600))


# ------------------------------------------------------------- capabilities
def gen_caps():
    for path in sorted(glob.glob(os.path.join(REPO, "core/capabilities/*/*.json"))):
        rel = os.path.relpath(path, REPO).replace(os.sep, "/")
        cloud = rel.split("/")[2]
        if cloud not in ("aws", "gcp", "azure"):
            continue
        svc = os.path.basename(path)[:-5]
        cn = CLOUD_NAME[cloud]
        try:
            j = jload(rel)
        except ValueError:
            continue
        for cid, v in sorted(j.items()):
            if not isinstance(v, dict) or "title" not in v or "level" not in v:
                continue
            title, lv = v["title"], v["level"]
            if not isinstance(lv, dict):
                continue
            nano, off = lv.get("nano", "n/a"), lv.get("offline", "n/a")
            lims = v.get("limitations") or []
            ans = (f"Yes. Vyomi {cn} {svc} supports \"{title}\" (capability {cid}). "
                   f"Nano: {LEVEL_WORD.get(nano, nano)}; offline appliance: {LEVEL_WORD.get(off, off)}.")
            if lims:
                ans += " Limitation: " + trunc(lims[0], 400)
            facts = [title, cid]
            fl = lims[0] if lims else ""
            if fl and len(fl) <= 120 and fl in src_text(rel) and fl in ans:
                facts.append(fl)
            add(f"{cloud}:cap:{cid}", cloud, "feature", f"{rel}#{cid}", facts,
                [f"Does Vyomi {cn} support \"{title}\"?",
                 f"How well does Vyomi cover {title} for {cn} {svc}?",
                 f"Is {title} full or limited in Vyomi Nano and offline?"],
                ans)
            api = v.get("api") or []
            if api:
                add(f"{cloud}:cap:api:{cid}", cloud, "api", f"{rel}#{cid}", [title] + api[:4],
                    [f"Which API calls back \"{title}\" in Vyomi {cn} {svc}?",
                     f"What operations does the {title} feature of {cn} {svc} use?"],
                    f"\"{title}\" ({cid}) in Vyomi {cn} {svc} is served by these API calls: "
                    + ", ".join(api) + ".")
            if v.get("tier"):
                t = v["tier"]
                tn = {"pro": "Pro and Max", "max": "Max only"}.get(t, t)
                add(f"{cloud}:cap:tier:{cid}", cloud, "feature", f"{rel}#{cid}", [title, t],
                    [f"Which Vyomi plan includes \"{title}\" ({cn} {svc})?",
                     f"Do I need a paid tier for {title} on {cn}?"],
                    f"\"{title}\" ({cid}) is gated to the {t} tier, meaning {tn}.")
    # tier rules
    src = "core/capabilities/_tiers.json"
    t = jload(src)
    for rk, rv in sorted(t["rules"].items()):
        cl = rk.split(".")[0]
        cloud = cl if cl in ("aws", "gcp", "azure") else "any"
        tier = rv.get("tier", "")
        tn = {"pro": "Pro and Max", "max": "Max only"}.get(tier, tier)
        add(f"{cloud}:tierrule:{rk}", cloud, "feature", f"{src}#rules", [rk, tier],
            [f"Which tier gates {rk} in Vyomi?", f"Is {rk} a Pro or Max feature?"],
            f"In Vyomi's tier map, {rk} requires tier '{tier}' ({tn}).")
    add("any:tierdoc", "any", "feature", src + "#$doc", ["pro = Pro and Max", "max = Max only"],
        ["What do the tier values pro and max mean in Vyomi's capability gating?",
         "How does Vyomi decide which features are Pro or Max?"],
        "In Vyomi's capability gating, tier: pro = Pro and Max, max = Max only. mesh: true means the "
        "feature needs a mesh. Unnamed capabilities are free.")


# ------------------------------------------------------------- API operations
def fence(code):
    return "```\n" + code.strip() + "\n```"


def snippet(s, sim):
    return s.replace("{sim}", sim)


def gen_ops():
    src = "cmd/vyomi/mcp_docs.json.gz"
    docs = jload(src)
    sim = "http://127.0.0.1:9000"
    for cloud in ("aws", "gcp", "azure"):
        cn = CLOUD_NAME[cloud]
        pool = []
        for sk, sv in sorted(docs["clouds"][cloud].items()):
            for api in sv.get("apis", []):
                for op in api.get("ops", []):
                    pool.append((sk, api, op))
        frac = min(1.0, OPS_PER_CLOUD / max(1, len(pool)))
        for sk, api, op in pool:
            n = op.get("n", "")
            okey = f"{cloud}:op:{sk}:{api['id']}:{n}"
            if hnum(okey, "samp") % 100000 >= frac * 100000:
                continue
            m_, u_, d_ = op.get("m", ""), op.get("u", ""), op.get("d", "")
            s = op.get("s", {})
            anchor = f"{src}#{cloud}.{sk}.{api['id']}.{n}"
            facts = [n]
            if d_ and d_ in src_text(src) and len(d_) < 300:
                facts.append(d_)
            if cloud == "aws":
                answer = f"{n} ({m_} {u_}) is available in Vyomi's {cn} {sk} API: {d_}"
                cli = s.get("cli", "")
                mm = re.search(r"aws --endpoint-url \{sim\} (\S+) (\S+)", cli)
            elif cloud == "gcp":
                answer = f"{n} ({m_} {u_}) is available in Vyomi's {cn} {api.get('title', sk)} API: {d_}"
                mm = None
            else:
                answer = (f"'{n}' ({m_}) is available for {api['id']} in Vyomi's {cn} {sk} API: {d_} "
                          f"It is served on the simulator ARM endpoint.")
                mm = None
            add(op_key(okey, "api"), cloud, "api", anchor, facts,
                [f"What does the {n} operation do in Vyomi {cn}?",
                 f"Is {n} supported by the Vyomi {cn} simulator, and what is it for?",
                 f"Explain the {cn} {sk} API call {n} on Vyomi."],
                answer)
            if cloud == "aws" and mm and s.get("cli"):
                f2 = [n, f"{mm.group(1)} {mm.group(2)}"]
                a2 = (f"{n} with the AWS CLI and the simulator endpoint:\n" + fence(snippet(s["cli"], sim)))
                if len(a2) < 1300:
                    add(op_key(okey, "cli"), cloud, "howto", anchor, f2,
                        [f"How do I run {n} with the AWS CLI against Vyomi?",
                         f"Give me the aws CLI command for {n} on the Vyomi simulator.",
                         f"Which aws {mm.group(1)} subcommand performs {n} in Vyomi?"],
                        a2)
                py = s.get("python", "")
                pm = re.search(r"client\.(\w+)\(", py)
                if pm:
                    a3 = f"{n} with boto3 pointed at the simulator:\n" + fence(snippet(py, sim))
                    if len(a3) < 1300:
                        add(op_key(okey, "py"), cloud, "howto", anchor,
                            [n, f"client.{pm.group(1)}(", "endpoint_url"] if "endpoint_url" in py else [n, f"client.{pm.group(1)}("],
                            [f"How do I call {n} with boto3 on Vyomi?",
                             f"Show boto3 code for {n} against the Vyomi simulator.",
                             f"Python example for the {sk} {n} call using the Vyomi endpoint?"],
                            a3)
                cu = s.get("curl", "")
                xm = re.search(r"X-Amz-Target: [\w.]+", cu)
                if xm:
                    a4 = f"{n} as a raw HTTP call to the simulator:\n" + fence(snippet(cu, sim))
                    if len(a4) < 1300:
                        add(op_key(okey, "curl"), cloud, "api", anchor, [n, xm.group(0)],
                            [f"What is the raw HTTP request for {n} on Vyomi?",
                             f"How do I call {n} with curl against the Vyomi AWS endpoint?"],
                            a4)
            elif cloud == "gcp":
                py = s.get("python", "")
                pm = re.search(r"\)\.(\w+)\(", py) or re.search(r"\.(\w+)\(\s*$", py, re.M)
                meth = re.search(r"(\w+)\(\s*(?:\w+=|\))", py.split("resp = ")[-1]) if py else None
                if py and meth and "static_discovery=True" in py:
                    a3 = f"{n} with googleapiclient pointed at the simulator:\n" + fence(snippet(py, sim))
                    if len(a3) < 1300:
                        add(op_key(okey, "py"), cloud, "howto", anchor,
                            [n, meth.group(1) + "(", "static_discovery=True"],
                            [f"How do I call {n} with the Google API Python client on Vyomi?",
                             f"Show Python code for {n} against the Vyomi {cn} simulator.",
                             f"Python example for {api.get('title', sk)} {n} using the Vyomi endpoint?"],
                            a3)
                cu = s.get("curl", "")
                if cu and u_ and u_ in cu:
                    a4 = f"{n} as a raw HTTP call to the simulator:\n" + fence(snippet(cu, sim))
                    if len(a4) < 1300:
                        add(op_key(okey, "curl"), cloud, "api", anchor, [n, u_],
                            [f"What is the REST path for {n} on Vyomi {cn}?",
                             f"How do I call {n} with curl against the Vyomi {cn} endpoint?"],
                            a4)
                js = s.get("javascript", "")
                if js and "rootUrl" in js:
                    a5 = f"{n} with the googleapis Node client:\n" + fence(snippet(js, sim))
                    if len(a5) < 1300:
                        add(op_key(okey, "js"), cloud, "howto", anchor, [n, "rootUrl"],
                            [f"How do I call {n} from Node.js against Vyomi {cn}?",
                             f"JavaScript example for {n} on the Vyomi simulator?"],
                            a5)
            else:  # azure
                cli = s.get("cli", "")
                am = re.search(r"^(az (?!rest|cloud|account)[a-z-]+ [^\n]*)$", cli, re.M)
                if am:
                    a2 = f"{n} on {api['id']} with the native Azure CLI after registering the Vyomi cloud:\n" + fence(snippet(cli, sim))
                    if len(a2) < 1500:
                        add(op_key(okey, "cli"), cloud, "howto", anchor, [api["id"], am.group(1)],
                            [f"How do I run '{n}' for {api['id']} with the az CLI on Vyomi?",
                             f"Which az command does {n} on {api['id']} map to in Vyomi?",
                             f"Give me the Azure CLI setup and command for {api['id']} {n} against Vyomi."],
                            a2)
                py = s.get("python", "")
                pm = re.search(r"from (azure\.mgmt\.\w+) import", py)
                if pm:
                    a3 = f"{n} on {api['id']} with the Azure Python SDK pointed at the simulator:\n" + fence(snippet(py, sim))
                    if len(a3) < 1500:
                        add(op_key(okey, "py"), cloud, "howto", anchor, [api["id"], pm.group(1)],
                            [f"How do I call {n} on {api['id']} with the Azure Python SDK in Vyomi?",
                             f"Python example for Azure {api['id']} against the Vyomi simulator?"],
                            a3)
                cu = s.get("curl", "")
                vm = re.search(r"api-version=[\w-]+", cu)
                if cu and vm:
                    a4 = f"{n} on {api['id']} as a raw ARM call to the simulator:\n" + fence(snippet(cu, sim))
                    if len(a4) < 1300:
                        add(op_key(okey, "curl"), cloud, "api", anchor, [api["id"], vm.group(0)],
                            [f"What is the ARM REST call for {n} on {api['id']} in Vyomi?",
                             f"Which api-version does Vyomi use for {api['id']}?"],
                            a4)


def op_key(okey, fmt):
    return f"{okey}:{fmt}"


# ----------------------------------------------------- wasm/docs categories
def gen_wasm_docs():
    for path in sorted(glob.glob(os.path.join(REPO, "wasm/docs/*/*.json"))):
        rel = os.path.relpath(path, REPO).replace(os.sep, "/")
        cloud = rel.split("/")[2]
        j = jload(rel)
        if not isinstance(j, dict) or not j.get("title") or not j.get("category"):
            continue
        cn = CLOUD_NAME.get(cloud, "Vyomi")
        t, c = j["title"], j["category"]
        tot = j.get("total")
        facts = [t, c]
        ans = f"In the Vyomi {cn} console documentation, {t} is listed under the category {c}."
        if isinstance(tot, int) and tot > 0:
            ans += f" The generated API reference documents {tot} operations for it."
        add(f"{cloud}:wd:{j.get('id', rel)}", cloud, "feature", rel + "#category", facts,
            [f"Which category is {t} in the Vyomi {cn} docs?",
             f"Where do I find {t} in the Vyomi {cn} API reference?"], ans)


# ---------------------------------------------------------- providers (ast)
def gen_providers():
    src = "providers/capabilities.py"
    tree = ast.parse(src_text(src))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            tgt = node.targets[0] if isinstance(node, ast.Assign) else node.target
            name = getattr(tgt, "id", "")
            m = re.match(r"(AWS|GCP|AZURE)_SERVICE_CAPABILITIES$", name)
            if not m:
                continue
            cloud = m.group(1).lower()
            cn = CLOUD_NAME[cloud]
            try:
                items = ast.literal_eval(node.value)
            except Exception:
                continue
            for it in items:
                if not isinstance(it, dict) or "id" not in it:
                    continue
                routes = it.get("routes", [])
                nm = it.get("name", it["id"])
                facts = [nm] + routes[:3]
                add(f"{cloud}:prov:{it['id']}", cloud, "api", f"{src}#{name}", facts,
                    [f"Which Vyomi API routes serve {cn} {nm}?",
                     f"What HTTP routes does the Vyomi appliance expose for {cn} {nm}?"],
                    f"Vyomi {cn} {nm} ({it.get('status', 'integrated')}) is exposed on: "
                    + ", ".join(routes) + ". " + it.get("summary", ""))
                if it.get("summary"):
                    add(f"{cloud}:prov:sum:{it['id']}", cloud, "feature", f"{src}#{name}",
                        [nm, it["summary"]],
                        [f"How is {cn} {nm} integrated in the Vyomi appliance?",
                         f"What is Vyomi's integration status for {cn} {nm}?"],
                        f"{cn} {nm} has status '{it.get('status', 'integrated')}' in the Vyomi appliance. "
                        + it["summary"])


# ------------------------------------------------------------------ env file
SECRET_RE = re.compile(r"(PASSWORD|SECRET|TOKEN|KEY|CREDENTIAL)", re.I)


def gen_env():
    src = ".env.example"
    lines = src_text(src).splitlines()
    comment = []
    for ln in lines:
        if not ln.strip():
            comment = []
            continue
        mm = re.match(r"^#?\s*([A-Z][A-Z0-9_]{3,})=(.*)$", ln)
        if ln.startswith("#") and not mm:
            comment.append(ln.lstrip("# ").rstrip())
            continue
        if mm:
            var, val = mm.group(1), mm.group(2).strip()
            desc = " ".join(c for c in comment if c and not set(c) <= set("─- "))
            comment = []
            if not desc or len(desc) < 12:
                continue
            secret = bool(SECRET_RE.search(var))
            shown = "" if secret else f" Example/default in .env.example: {var}={val}."
            commented = ln.startswith("#")
            ans = (f"{var}: {desc}" + shown
                   + (" It is commented out by default." if commented else "")
                   + (" Its value is a credential: set your own and never share it." if secret else ""))
            add(f"any:env:{var}", "any", "config", f"{src}#{var}", [var],
                [f"What does {var} control in Vyomi?",
                 f"Which environment variable controls: {lead(desc, 80)}?",
                 f"How do I set {var} for the Vyomi docker compose stack?"],
                ans)
            comment = []
        else:
            comment = []


# ------------------------------------------------------------------ compose
def gen_compose():
    src = "docker-compose.appliance.yml"
    txt = src_text(src)
    block = None
    cur = {}
    in_services = False
    svcs = []
    for ln in txt.splitlines():
        if re.match(r"^services:", ln):
            in_services = True
            continue
        if re.match(r"^\S", ln) and not ln.startswith("services:"):
            in_services = False
        if not in_services:
            continue
        m = re.match(r"^  ([\w.-]+):\s*$", ln)
        if m:
            cur = {"name": m.group(1), "ports": [], "image": None, "env": []}
            svcs.append(cur)
            block = None
            continue
        if not cur:
            continue
        mi = re.match(r"^    image:\s*(\S+)", ln)
        if mi:
            cur["image"] = mi.group(1)
        if re.match(r"^    ports:", ln):
            block = "ports"
            continue
        if re.match(r"^    environment:", ln):
            block = "env"
            continue
        if block == "env":
            me = re.match(r"^      (?:- )?([A-Z][A-Z0-9_]+)\s*[:=]\s*(.*?)\s*(?:#.*)?$", ln)
            if me:
                cur["env"].append((me.group(1), me.group(2).strip().strip('"\'')))
                continue
            if re.match(r"^      \S", ln) or not ln.strip():
                continue
            block = None
        if block == "ports":
            mp = re.match(r'^      - "?([^"#\s]+)"?', ln)
            if mp:
                cur["ports"].append(mp.group(1))
                continue
            block = None
    names = [s["name"] for s in svcs]
    if names:
        add("any:compose:list", "any", "config", f"{src}#services", names[:6],
            ["Which containers does the Vyomi appliance compose file define?",
             "What services are in docker-compose.appliance.yml?",
             "List the backend containers in the Vyomi appliance stack."],
            "docker-compose.appliance.yml defines these services: " + ", ".join(names) + ".")
    for s in svcs:
        nm = s["name"]
        if s["ports"]:
            cloud = {"cloudlearn-elasticmq": "aws", "vyomi-dynamodb": "aws", "cloudlearn-firestore": "gcp",
                     "cloudlearn-pubsub": "gcp", "vyomi-gcs": "gcp", "vyomi-azurite": "azure"}.get(nm, "any")
            add(f"any:compose:ports:{nm}", cloud, "config", f"{src}#{nm}", [nm] + s["ports"][:2],
                [f"What ports does the {nm} service publish in the Vyomi appliance compose file?",
                 f"How do I connect to {nm} in the Vyomi docker compose stack?"],
                f"In docker-compose.appliance.yml, the {nm} service publishes: " + ", ".join(s["ports"]) + ".")
        if s["env"]:
            names = [k for k, _ in s["env"]]
            add(f"any:compose:envs:{nm}", "any", "config", f"{src}#{nm}", names[:3],
                [f"Which environment variables does the {nm} container get in the Vyomi appliance compose file?",
                 f"What configuration does the {nm} service take through environment variables?"],
                f"In docker-compose.appliance.yml the {nm} service sets: " + ", ".join(names) + ".")
            for k, v in s["env"]:
                if SECRET_RE.search(k) or SECRET_RE.search(v) or len(v) > 160:
                    shown = " Its value is a credential and is not shown here."
                else:
                    shown = f" It is set to {v or '(empty)'}."
                add(f"any:compose:env:{nm}:{k}", "any", "config", f"{src}#{nm}", [k, nm],
                    [f"What does {k} do for the {nm} container in Vyomi?",
                     f"How is {k} set on the {nm} service in the appliance compose file?",
                     f"Where is {k} configured in the Vyomi stack?"],
                    f"{k} is an environment variable of the {nm} service in docker-compose.appliance.yml." + shown)
        if s["image"] and "${" not in s["image"]:
            add(f"any:compose:image:{nm}", "any", "config", f"{src}#{nm}", [nm, s["image"]],
                [f"Which image does the {nm} container use in the Vyomi appliance compose file?"],
                f"The {nm} service in docker-compose.appliance.yml uses the image {s['image']}.")


# ----------------------------------------------------------------- markdown
BAD_RE = re.compile(r"ghp_[A-Za-z0-9]{10,}|AKIA[A-Z0-9]{12,}|-----BEGIN|sk-[A-Za-z0-9]{20,}")


def md_files():
    out = ["README.md", "courses/README.md"]
    out += sorted(os.path.relpath(p, REPO).replace(os.sep, "/")
                  for p in glob.glob(os.path.join(REPO, "docs/guides/*.md")))
    out += sorted(os.path.relpath(p, REPO).replace(os.sep, "/")
                  for p in glob.glob(os.path.join(REPO, "docs/releases/v4*.md")))
    out += sorted(os.path.relpath(p, REPO).replace(os.sep, "/")
                  for p in glob.glob(os.path.join(REPO, "courses/**/README.md"), recursive=True)
                  if os.path.relpath(p, REPO) != "courses/README.md")
    return out


def md_sections(text):
    secs, cur, fence_on = [], None, False
    for ln in text.splitlines():
        if ln.strip().startswith("```"):
            fence_on = not fence_on
        h = None if fence_on else re.match(r"^(#{1,3})\s+(.+?)\s*$", ln)
        if h and not ln.strip().startswith("```"):
            cur = {"level": len(h.group(1)), "h": h.group(2), "lines": []}
            secs.append(cur)
        elif cur is not None:
            cur["lines"].append(ln)
    return secs


def clean_md(s):
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"\[!\[[^\n]*", "", s)
    return s


def md_cat(rel):
    if rel.startswith("docs/releases"):
        return "feature"
    if "api-and-sdk" in rel:
        return "api"
    if rel.startswith("courses") or "INSTALL" in rel or "tunnel" in rel:
        return "howto"
    return "feature"


def gen_markdown():
    for rel in md_files():
        text = src_text(rel)
        parts = rel.split("/")
        cloud = next((p for p in parts if p in ("aws", "gcp", "azure")), "any")
        cn = CLOUD_NAME[cloud]
        h1 = re.search(r"^#\s+(.+)$", text, re.M)
        doc = (h1.group(1) if h1 else rel).strip()
        doc = re.sub(r"[`*]", "", doc)
        for si, sec in enumerate(md_sections(text)):
            h = sec["h"]
            if re.search(r"[`*\[\]]", h) or len(h) < 3:
                continue
            body, infence, total = [], False, 0
            for ln in sec["lines"]:
                if ln.strip().startswith("```"):
                    infence = not infence
                body.append(ln)
                total += len(ln) + 1
                if total > 700 and not infence:
                    break
                if total > 1500:
                    break
            if infence:
                continue
            btxt = clean_md("\n".join(body)).strip()
            if len(btxt) < 90 or BAD_RE.search(btxt) or btxt.count("|") > 12:
                continue
            raw_body = "\n".join(body)
            toks = []
            for t in re.findall(r"`([^`\n]{3,50})`", raw_body) + re.findall(r"\*\*([^*\n]{3,50})\*\*", raw_body):
                if t not in toks and t in btxt:
                    toks.append(t)
            facts = [h] + toks[:2]
            answer = f"{h}: {btxt}"
            add(f"{cloud}:md:{rel}:{si}", cloud, md_cat(rel), f"{rel}#{re.sub(r'[^a-z0-9]+', '-', h.lower()).strip('-')}",
                facts,
                [f"What does the \"{h}\" section of {doc} say about Vyomi?",
                 f"Explain \"{h}\" from {doc} in Vyomi.",
                 f"I need to know about {h} in Vyomi ({cn if cloud != 'any' else 'general'}). What should I know?"],
                answer)


# ------------------------------------------------------------------- output
def norm_q(q):
    return " ".join(sorted(set(re.sub(r"[^a-z0-9]+", " ", q.lower()).split())))


CLOUD_CAP = 1500  # max training records per aws/gcp/azure (keeps clouds comparable to each other)


def balance(entries):
    """Deterministic key-level cap: each of aws/gcp/azure gets at most CLOUD_CAP records, spread evenly over
    the four categories (unused quota flows to the categories that have more); `any` is kept whole."""
    keep = set()
    for cloud in ("aws", "gcp", "azure", "any"):
        by = {}
        for e in entries:
            if e[1] == cloud:
                by.setdefault(e[2], []).append(e)
        if cloud == "any":
            keep.update(e[0] for es in by.values() for e in es)
            continue
        for es in by.values():
            es.sort(key=lambda e: hnum(e[0], "bal"))
        cursors = {c: 0 for c in by}
        used = 0
        progress = True
        while used < CLOUD_CAP and progress:  # round-robin one key per category per pass
            progress = False
            for c in sorted(by):
                i = cursors[c]
                if i < len(by[c]) and used < CLOUD_CAP:
                    e = by[c][i]
                    cursors[c] += 1
                    keep.add(e[0])
                    used += len(e[5])
                    progress = True
    return keep


def build():
    ENTRIES.clear()
    STATS["dropped_ungrounded"] = 0
    for g in (gen_registry, gen_matrix, gen_caps, gen_ops, gen_wasm_docs, gen_providers, gen_env,
              gen_compose, gen_markdown):
        g()
    ENTRIES.sort(key=lambda e: e[0])
    keep = balance([e for e in ENTRIES if not is_heldout(e[0])])
    records, held, seen, used = [], [], set(), {}
    for key, cloud, cat, source, facts, qs, answer in ENTRIES:
        if is_heldout(key):
            held.append({"key": key, "cloud": cloud, "category": cat, "source": source, "facts": facts,
                         "context_answer": answer})
            continue
        if key not in keep:
            continue
        for q in qs:
            nq = norm_q(q)
            if nq in seen:
                continue
            seen.add(nq)
            records.append({"kind": "qa", "cloud": cloud,
                            "messages": [{"role": "system", "content": SYSTEM},
                                         {"role": "user", "content": q},
                                         {"role": "assistant", "content": answer}],
                            "source": source, "facts": facts, "category": cat, "key": key})
            sf = source.split("#")[0]
            used[sf] = used.get(sf, 0) + 1
    for i, r in enumerate(records):
        r["id"] = f"qa-{i + 1:06d}"
        # put id first for readability
    records = [{"id": r["id"], **{k: v for k, v in r.items() if k != "id"}} for r in records]
    return records, held, used


def main():
    records, held, used = build()
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "qa.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n")
    srcs = [{"path": p, "sha256": sha256_file(p), "records": n} for p, n in sorted(used.items())]
    with open(os.path.join(DATA, "sources.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"generator": "gen/gen_qa.py", "sources": srcs}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    with open(os.path.join(DATA, "qa_heldout_keys.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"rule": f"sha256(key)[:12] as int % {HOLDOUT_MOD} == 0", "count": len(held),
                   "keys": held}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    by = {}
    for r in records:
        by.setdefault(r["cloud"], {}).setdefault(r["category"], 0)
        by[r["cloud"]][r["category"]] += 1
    print(json.dumps({"records": len(records), "heldout_keys": len(held), "sources": len(srcs),
                      "dropped_ungrounded": STATS["dropped_ungrounded"], "by_cloud_category": by}, indent=1))


if __name__ == "__main__":
    sys.exit(main())
