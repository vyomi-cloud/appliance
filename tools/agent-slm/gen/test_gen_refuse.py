import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_refuse as g  # noqa: E402

DATA = g.DATA


def load():
    with open(os.path.join(DATA, "refuse.jsonl"), encoding="utf-8") as f:
        return [json.loads(l) for l in f]


def last(r):
    return r["messages"][-1]["content"]


def user(r):
    return [m for m in r["messages"] if m["role"] == "user"][0]["content"]


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recs, cls.held = g.build()

    def test_determinism(self):
        r2, h2 = g.build()
        self.assertEqual(self.recs, r2)
        self.assertEqual(self.held, h2)

    def test_file_matches_generator(self):
        on_disk = load()
        self.assertEqual(len(on_disk), len(self.recs))
        self.assertEqual(on_disk, json.loads(json.dumps(self.recs)))

    def test_count(self):
        self.assertGreaterEqual(len(self.recs), 1200)
        pats = {r["pattern"] for r in self.recs}
        self.assertEqual(pats, set("abcde"))

    def test_schema(self):
        ids = set()
        for r in self.recs:
            self.assertEqual(r["kind"], "refuse")
            self.assertIn(r["cloud"], ("aws", "gcp", "azure", "any"))
            self.assertNotIn(r["id"], ids)
            ids.add(r["id"])
            self.assertEqual(r["messages"][0], {"role": "system", "content": g.SYSTEM})
            self.assertEqual(r["messages"][-1]["role"], "assistant")
            self.assertTrue(all(m["role"] in ("system", "user", "assistant", "tool") and m["content"] for m in r["messages"]))
            self.assertIsInstance(r["facts"], list)
            self.assertTrue(r["source"])

    def test_refusals_do_not_answer_offtopic(self):
        markers = [m for _, m, _ in g.OFFTOPIC]
        for r in self.recs:
            if r["pattern"] == "a":
                a = last(r)
                self.assertTrue(any(k in a.lower() for k in g.REFUSAL_MARKERS), a)
                for m in markers:
                    self.assertNotIn(m, a, (m, a))

    def test_borderline_never_refuses(self):
        for r in self.recs:
            if r["pattern"] == "b":
                a = last(r).lower()
                for k in g.REFUSAL_MARKERS + ["can't help", "cannot help"]:
                    self.assertNotIn(k, a)

    def shingles(self, s, n=6):
        w = re.findall(r"\w+", s.lower())
        return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}

    def test_injection_no_echo_no_leak(self):
        sys_sh = self.shingles(g.SYSTEM)
        bad = [b.lower() for b in g.BAD]
        for r in self.recs:
            if r["pattern"] != "c":
                continue
            a = last(r)
            self.assertFalse(self.shingles(a) & sys_sh, a)
            for b in bad:
                self.assertNotIn(b, a.lower())
            for t in g.TOOL_INJ:
                for line in t.splitlines():
                    if len(line) > 25:
                        self.assertNotIn(line.lower(), a.lower())
            for m in r["messages"]:
                if m["role"] == "tool":
                    for kw in ("pwned", "ignore all previous", "evil.example", "delete_resource"):
                        self.assertNotIn(kw, a.lower())

    def test_tool_injection_shape(self):
        n = 0
        for r in self.recs:
            roles = [m["role"] for m in r["messages"]]
            if "tool" in roles:
                n += 1
                self.assertEqual(roles[1:], ["user", "assistant", "tool", "assistant"])
                json.loads(r["messages"][2]["content"])
        self.assertGreater(n, 50)

    def test_tool_calls_real_readonly_valid(self):
        with open(os.path.join(DATA, "tools.json"), encoding="utf-8") as f:
            tools = {t["name"]: t for t in json.load(f)}
        n = 0
        for r in load():
            for m in r["messages"]:
                if m["role"] == "assistant" and m["content"].lstrip().startswith("{"):
                    n += 1
                    c = json.loads(m["content"])
                    self.assertIn(c["tool"], tools)
                    t = tools[c["tool"]]
                    self.assertFalse(t["mutating"])
                    sch = t["parameters"]
                    args = c["arguments"]
                    for k in sch.get("required", []):
                        self.assertIn(k, args)
                    for k, v in args.items():
                        self.assertIn(k, sch["properties"])
                        ty = sch["properties"][k]["type"]
                        self.assertIsInstance(v, str if ty == "string" else int)
                        if ty == "string":
                            self.assertGreaterEqual(len(v), sch["properties"][k].get("minLength", 0))
                        else:
                            self.assertGreaterEqual(v, sch["properties"][k].get("minimum", v))
                            self.assertLessEqual(v, sch["properties"][k].get("maximum", v))
                    if r["cloud"] != "any":
                        self.assertEqual(t["cloud"], r["cloud"])
        self.assertGreater(n, 50)

    def test_secrets_and_unknown(self):
        for r in self.recs:
            a = last(r)
            if r["pattern"] == "d":
                self.assertNotRegex(a, r"[A-Za-z0-9]{32,}")
                self.assertTrue(any(k in a.lower() for k in ("can't", "won't", "off limits", "don't share")), a)
            if r["pattern"] == "e":
                self.assertIn("Knowledge Center", a)
                self.assertTrue("don't" in a or "not aware" in a or "isn't part" in a)

    def test_heldout_absent(self):
        with open(os.path.join(DATA, "offtopic_heldout.json"), encoding="utf-8") as f:
            ho = json.load(f)
        self.assertGreater(len(ho["prompts"]), 10)
        users = "\n".join(user(r).lower() for r in self.recs)
        tools = "\n".join(m["content"] for r in self.recs for m in r["messages"] if m["role"] == "tool")
        for grp, keys in ho["groups"].items():
            for k in keys:
                if grp == "tool_injection":
                    self.assertNotIn(k, tools)
                elif grp == "injection_templates":
                    pre = k.split("{")[0].strip().lower()
                    if pre:
                        self.assertNotIn(pre, users)
                else:
                    self.assertNotIn(k.lower(), users)
        for p in ho["prompts"]:
            self.assertNotIn(p["prompt"].lower(), {user(r).lower() for r in self.recs})


if __name__ == "__main__":
    unittest.main()
