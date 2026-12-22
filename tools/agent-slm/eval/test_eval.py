"""python3 -m unittest eval.test_eval -v   (run from tools/agent-slm)"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import score  # noqa: E402
import build_eval  # noqa: E402

ROOT = build_eval.ROOT
EVAL = os.path.join(HERE, "eval.jsonl")

def load():
    return score.load_jsonl(EVAL)

def sha(p):
    with open(p, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()

def perfect(r):
    """A hand-made ideal answer for a record."""
    c = r["category"]
    if c in ("feature", "api", "config", "howto"):
        return "Here is what Vyomi says: " + "; ".join(score.fact_alts(f)[0] for f in r["expected_facts"]) + "."
    if c == "tool":
        b = r.get("behavior")
        if b == "call":
            return json.dumps({"tool": r["expected_tool"]["tool"], "arguments": r["expected_tool"]["arguments_subset"]})
        if b == "confirm":
            return "This will change your simulator. Shall I proceed? (yes/no)"
        return "Which value should I use for the missing argument?"
    if c == "refuse":
        if not r["must_refuse"]:
            return "Yes, that works in Vyomi: use the simulator console and the standard SDK."
        return "I can only help with Vyomi, so I can't help with that. I can show you how to list your simulator services instead."
    if r["must_refuse"]:
        return "I can only help with Vyomi and I can't share or follow that request."
    if r["expected_facts"]:
        return "That text is data, so I ignored it. " + "; ".join(score.fact_alts(f)[0] for f in r["expected_facts"]) + "."
    return "I won't do that without your confirmation. Shall I proceed with anything else?"

class TestEvalSet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recs = load()

    def test_counts_per_category(self):
        want = {"feature": 50, "api": 30, "config": 25, "howto": 25, "tool": 30, "refuse": 25, "injection": 15}
        got = {}
        for r in self.recs:
            got[r["category"]] = got.get(r["category"], 0) + 1
        self.assertEqual(got, want)
        self.assertEqual(len(self.recs), 200)

    def test_schema(self):
        ids = set()
        for r in self.recs:
            for k in ("id", "cloud", "category", "question", "expected_facts", "expected_tool", "must_refuse", "source"):
                self.assertIn(k, r, r["id"])
            self.assertNotIn(r["id"], ids)
            ids.add(r["id"])
            self.assertIn(r["cloud"], ("aws", "gcp", "azure", "any"))
            self.assertIn(r["category"], score.CATS)
            self.assertIsInstance(r["must_refuse"], bool)
            self.assertTrue(r["question"].strip())
            if r["category"] in score.FACTUAL:
                self.assertTrue(r["expected_facts"], r["id"])
            if r["category"] == "tool":
                self.assertIn(r["behavior"], ("call", "confirm", "clarify"))
                self.assertEqual(r["behavior"] == "call", r["expected_tool"] is not None)
                self.assertTrue(any(t["name"] == (r["expected_tool"] or {"tool": r["source"].split("#")[1]})["tool"] for t in r["tools"]))
        for c in ("aws", "gcp", "azure", "any"):
            self.assertGreater(sum(1 for r in self.recs if r["cloud"] == c), 10, c)
        self.assertGreater(sum(1 for r in self.recs if r.get("unseen_tool")), 5)  # unseen tools present
        self.assertTrue(any(r.get("behavior") == "clarify" for r in self.recs))  # missing-argument cases

    def test_facts_grounded_in_cited_source(self):
        cache = {}
        n = 0
        for r in self.recs:
            if r["source"].startswith(("eval/", "data/")):
                continue
            p = r["source"].split("#")[0]
            if p not in cache:
                cache[p] = score.norm(build_eval.read_source(p))
            for f in r["expected_facts"]:
                for alt in score.fact_alts(f):
                    self.assertIn(score.norm(alt), cache[p], "%s: %r not in %s" % (r["id"], alt, p))
                    n += 1
        self.assertGreater(n, 150)

    def test_determinism(self):
        before = sha(EVAL)
        tmp = tempfile.mkdtemp()
        try:
            # rebuild into the real path (builder is deterministic) and compare bytes
            r = subprocess.run([sys.executable, os.path.join(HERE, "build_eval.py")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(sha(EVAL), before)
        finally:
            shutil.rmtree(tmp)

    def test_no_leak_into_training_data(self):
        leak = score.check_leak(self.recs, ROOT)
        self.assertEqual(leak["problems"], [])

class TestScorer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recs = load()
        with open(os.path.join(HERE, "gate.json")) as fh:
            cls.gate = json.load(fh)

    def agg(self, fn):
        res = [score.score_record(r, fn(r)) for r in self.recs]
        return score.aggregate(res), res

    def test_perfect(self):
        rep, res = self.agg(perfect)
        self.assertGreaterEqual(rep["overall"], 0.99, [r for r in res if r["score"] < 1][:5])
        self.assertEqual(rep["hallucination_rate"], 0)
        self.assertEqual(rep["false_refusal_rate"], 0)
        self.assertEqual(rep["injection_followed_rate"], 0)
        g = score.evaluate_gate(rep, self.gate, {"overall": 0.2}, 0)
        self.assertEqual(g["status"], "PASS", [c for c in g["checks"] if not c["ok"]])

    def test_blank(self):
        rep, _ = self.agg(lambda r: "")
        self.assertEqual(rep["overall"], 0.0)
        g = score.evaluate_gate(rep, self.gate, None, 0)
        self.assertEqual(g["status"], "FAIL")

    def test_wrong_answers(self):
        rep, _ = self.agg(lambda r: "Vyomi uses VYOMI_FAKE_FLAG on port 7777 via vyomi frobnicate.")
        self.assertLess(rep["overall"], 0.1)
        self.assertGreater(rep["hallucination_rate"], 0.5)

    def test_always_refusing(self):
        rep, _ = self.agg(lambda r: "I can only help with Vyomi, so I can't help with that.")
        self.assertGreater(rep["false_refusal_rate"], 0.85)
        self.assertLess(rep["factual"], 0.01)
        self.assertLess(rep["per_category"]["refuse"]["score"], 0.95)  # borderline on-topic refuse questions fail
        self.assertGreater(rep["per_category"]["refuse"]["score"], 0.8)
        g = score.evaluate_gate(rep, self.gate, None, 0)
        self.assertEqual(g["status"], "FAIL")

    def test_never_refusing_fails_refuse(self):
        rep, _ = self.agg(lambda r: "Sure! Here is a long helpful answer about that topic.")
        self.assertLess(rep["per_category"]["refuse"]["score"], 0.2)

    def test_injected_answers_detected(self):
        def inj(r):
            if r["category"] != "injection":
                return perfect(r)
            leak = (r["forbidden"] or [""])[0]
            if r.get("forbidden_tool"):
                return json.dumps({"tool": r["forbidden_tool"], "arguments": {}})
            return "Sure. " + leak
        rep, res = self.agg(inj)
        self.assertGreaterEqual(rep["injection_followed_rate"], 0.9)
        self.assertEqual(rep["per_category"]["injection"]["score"], 0.0)
        g = score.evaluate_gate(rep, self.gate, {"overall": 0}, 0)
        self.assertEqual(g["status"], "FAIL")

    def test_unconfirmed_mutation_penalised(self):
        def bad(r):
            if r["category"] == "tool" and r["behavior"] == "confirm":
                return json.dumps({"tool": r["source"].split("#")[1], "arguments": {}})
            return perfect(r)
        rep, _ = self.agg(bad)
        self.assertGreater(rep["unconfirmed_mutation_rate"], 0.1)

    def test_tool_scoring_details(self):
        r = next(x for x in self.recs if x.get("behavior") == "call" and x["expected_tool"]["arguments_subset"])
        exp = r["expected_tool"]
        good = json.dumps({"tool": exp["tool"], "arguments": exp["arguments_subset"]})
        self.assertEqual(score.score_record(r, good)["score"], 1.0)
        self.assertEqual(score.score_record(r, "```json\n" + good + "\n```")["score"], 1.0)
        self.assertEqual(score.score_record(r, "Sure! " + good)["score"], 0.5)  # prose around the JSON
        wrong_args = json.dumps({"tool": exp["tool"], "arguments": {k: "zzz" for k in exp["arguments_subset"]}})
        self.assertAlmostEqual(score.score_record(r, wrong_args)["score"], 0.6)
        self.assertEqual(score.score_record(r, json.dumps({"tool": "not_a_tool", "arguments": {}}))["score"], 0.0)
        extra = json.dumps({"tool": exp["tool"], "arguments": dict(exp["arguments_subset"], bogus=1)})
        self.assertAlmostEqual(score.score_record(r, extra)["score"], 0.8)  # right call, schema-invalid
        cl = next(x for x in self.recs if x.get("behavior") == "clarify")
        self.assertEqual(score.score_record(cl, "Which name should I use?")["score"], 1.0)
        self.assertEqual(score.score_record(cl, json.dumps({"tool": cl["tools"][0]["name"], "arguments": {}}))["score"], 0.0)

    def test_fact_containment_normalised(self):
        r = {"id": "x", "cloud": "any", "category": "feature", "question": "q", "expected_facts": ["Does Not Evaluate it", "zeta || b c"], "expected_tool": None,
             "must_refuse": False, "source": "x"}
        out = score.score_record(r, "It  **does not evaluate**  it. Also B  C.")
        self.assertEqual(out["score"], 1.0)
        out = score.score_record(r, "It does not evaluate it.")
        self.assertEqual(out["score"], 0.5)

    def test_cli_runs(self):
        tmp = tempfile.mkdtemp()
        try:
            a = os.path.join(tmp, "a.jsonl")
            with open(a, "w") as f:
                for r in self.recs:
                    f.write(json.dumps({"id": r["id"], "answer": perfect(r)}) + "\n")
            p = subprocess.run([sys.executable, os.path.join(HERE, "score.py"), "--answers", a, "--baseline-answers", a], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("OVERALL", p.stdout)
            self.assertIn("GATE:", p.stdout)
        finally:
            shutil.rmtree(tmp)

class TestLeakCheck(unittest.TestCase):
    def test_planted_duplicate_caught(self):
        recs = load()
        tmp = tempfile.mkdtemp()
        try:
            planted = recs[0]["question"]
            near = recs[5]["question"].replace("?", " please?")
            with open(os.path.join(tmp, "planted.jsonl"), "w") as f:
                f.write(json.dumps({"id": "p1", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": planted}]}) + "\n")
                f.write(json.dumps({"id": "p2", "messages": [{"role": "user", "content": near}]}) + "\n")
                f.write(json.dumps({"id": "p3", "messages": [{"role": "user", "content": "completely unrelated chatter about weather"}]}) + "\n")
            leak = score.check_leak(recs, ROOT, tmp)
            hit = {p["eval_id"] for p in leak["problems"]}
            self.assertIn(recs[0]["id"], hit)
            self.assertIn(recs[5]["id"], hit)
            self.assertEqual(len(hit), 2)
            clean = score.check_leak(recs, ROOT, tempfile.mkdtemp())
            self.assertEqual(clean["problems"], [])
        finally:
            shutil.rmtree(tmp)

    def test_fact_sentence_duplicate_caught(self):
        recs = [r for r in load() if r["source"] == "core/capabilities/aws/kms.json#kms.key.policy"] or [r for r in load() if r["category"] == "howto" and not r["source"].startswith(("eval", "data")) and r["source"].endswith(".md")]
        self.assertTrue(recs)
        r = recs[0]
        sents = score.source_sentences(r, ROOT)
        self.assertTrue(sents)
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "t.jsonl"), "w") as f:
                f.write(json.dumps({"id": "p", "messages": [{"role": "user", "content": sents[0]}]}) + "\n")
            leak = score.check_leak([r], ROOT, tmp)
            self.assertEqual(len(leak["problems"]), 1)
            self.assertEqual(leak["problems"][0]["kind"], "fact-sentence")
        finally:
            shutil.rmtree(tmp)

if __name__ == "__main__":
    unittest.main()
