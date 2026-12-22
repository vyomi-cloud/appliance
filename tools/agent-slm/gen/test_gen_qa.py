import hashlib
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import gen_qa  # noqa: E402

DATA = os.path.join(TOOL, "data")


def run_gen():
    subprocess.run([sys.executable, os.path.join(HERE, "gen_qa.py")], check=True, stdout=subprocess.DEVNULL)


def snap():
    return {f: open(os.path.join(DATA, f), "rb").read()
            for f in ("qa.jsonl", "sources.json", "qa_heldout_keys.json")}


def records():
    return [json.loads(l) for l in open(os.path.join(DATA, "qa.jsonl"), encoding="utf-8")]


class GenQATest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run_gen()
        cls.first = snap()
        cls.recs = records()

    def test_determinism(self):
        run_gen()
        self.assertEqual(self.first, snap())

    def test_count_and_balance(self):
        self.assertGreaterEqual(len(self.recs), 3000)
        self.assertEqual({r["cloud"] for r in self.recs}, {"aws", "gcp", "azure", "any"})
        self.assertEqual({r["category"] for r in self.recs}, {"feature", "api", "config", "howto"})
        for c in ("aws", "gcp", "azure"):
            self.assertGreater(sum(1 for r in self.recs if r["cloud"] == c), 600, c)

    def test_schema(self):
        sysprompt = open(os.path.join(DATA, "system_prompt.txt"), encoding="utf-8").read().strip()
        for r in self.recs:
            self.assertEqual(r["kind"], "qa")
            self.assertIn(r["cloud"], ("aws", "gcp", "azure", "any"))
            self.assertRegex(r["id"], r"^qa-\d{6}$")
            m = r["messages"]
            self.assertEqual([x["role"] for x in m], ["system", "user", "assistant"])
            self.assertEqual(m[0]["content"], sysprompt)
            self.assertTrue(m[1]["content"].strip() and m[2]["content"].strip())
            self.assertIn("#", r["source"])
            self.assertTrue(r["facts"] and all(isinstance(f, str) and f for f in r["facts"]))

    def test_facts_grounded(self):
        for r in self.recs:
            ans = r["messages"][2]["content"]
            text = gen_qa.src_text(r["source"].split("#")[0])
            for f in r["facts"]:
                self.assertIn(f, ans, r["id"])
                self.assertIn(f, text, r["id"] + " " + r["source"])

    def test_no_duplicates(self):
        ids = [r["id"] for r in self.recs]
        self.assertEqual(len(ids), len(set(ids)))
        qs = [r["messages"][1]["content"] for r in self.recs]
        self.assertEqual(len(qs), len(set(qs)))
        nq = [gen_qa.norm_q(q) for q in qs]
        self.assertEqual(len(nq), len(set(nq)))

    def test_heldout_absent(self):
        held = json.load(open(os.path.join(DATA, "qa_heldout_keys.json"), encoding="utf-8"))
        keys = {k["key"] for k in held["keys"]}
        self.assertTrue(keys)
        self.assertFalse(keys & {r["key"] for r in self.recs})
        for k in keys:
            self.assertTrue(gen_qa.is_heldout(k))
        for r in self.recs:
            self.assertFalse(gen_qa.is_heldout(r["key"]))
        for k in held["keys"]:
            self.assertTrue(k["facts"] and k["source"])

    def test_sources_listed(self):
        src = json.load(open(os.path.join(DATA, "sources.json"), encoding="utf-8"))["sources"]
        used = {r["source"].split("#")[0] for r in self.recs}
        self.assertEqual(used, {s["path"] for s in src})
        for s in src:
            p = os.path.join(gen_qa.REPO, s["path"])
            self.assertEqual(hashlib.sha256(open(p, "rb").read()).hexdigest(), s["sha256"])


if __name__ == "__main__":
    unittest.main()
