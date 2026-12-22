import hashlib, json, os, re, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_tools as g

DATA = g.DATA


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools, cls.held, cls.recs = g.main()
        cls.by = {t["name"]: t for t in cls.tools}

    def calls(self, r):
        out = []
        for i, m in enumerate(r["messages"]):
            if m["role"] == "assistant" and m["content"].startswith("{"):
                out.append((i, json.loads(m["content"])))
        return out

    def test_determinism(self):
        files = ["tools.json", "tool_calls.jsonl", "tools_heldout.json"]
        before = [sha(os.path.join(DATA, f)) for f in files]
        g.main()
        self.assertEqual(before, [sha(os.path.join(DATA, f)) for f in files])

    def test_counts_and_tool_list(self):
        self.assertGreaterEqual(len(self.recs), 1500)
        self.assertTrue(40 <= len(self.tools) <= 120)
        self.assertEqual({t["cloud"] for t in self.tools}, {"aws", "gcp", "azure"})
        for t in self.tools:
            self.assertEqual(set(t), {"name", "description", "parameters", "cloud", "mutating", "source"})
        for pat in "abcd":
            self.assertTrue(any(r["pattern"] == pat for r in self.recs))

    def test_schema_validity(self):
        for r in self.recs:
            self.assertEqual(r["kind"], "tool")
            for i, c in self.calls(r):
                self.assertEqual(set(c), {"tool", "arguments"})
                self.assertIn(c["tool"], self.by)
                self.assertEqual(g.validate(c["arguments"], self.by[c["tool"]]["parameters"]), [], r["id"])

    def test_validator_rejects(self):
        sch = self.by["aws_s3_create_bucket"]["parameters"]
        self.assertTrue(g.validate({}, sch))
        self.assertTrue(g.validate({"bucket": "a", "x": 1}, sch))
        self.assertTrue(g.validate({"bucket": 5}, sch))

    def test_mutating_confirmed(self):
        n = 0
        for r in self.recs:
            for i, c in self.calls(r):
                if self.by[c["tool"]]["mutating"]:
                    n += 1
                    m = r["messages"]
                    self.assertEqual(m[i - 1]["role"], "user", r["id"])
                    self.assertIn(m[i - 1]["content"], g.YES, r["id"])
                    self.assertEqual(m[i - 2]["role"], "assistant", r["id"])
                    self.assertFalse(m[i - 2]["content"].startswith("{"))
                    self.assertTrue("yes/no" in m[i - 2]["content"] or "Reply yes" in m[i - 2]["content"])
        self.assertGreater(n, 500)

    def test_args_grounded_in_user_text(self):
        for r in self.recs:
            users = " ".join(m["content"] for m in r["messages"] if m["role"] == "user")
            for i, c in self.calls(r):
                for k, v in c["arguments"].items():
                    s = json.dumps(v, separators=(",", ":"), ensure_ascii=False) if isinstance(v, dict) else str(v)
                    self.assertIn(s, users, (r["id"], k))

    def test_missing_arg_never_guessed(self):
        cs = [r for r in self.recs if r["pattern"] == "c"]
        self.assertGreater(len(cs), 300)
        for r in cs:
            m = r["messages"]
            q = m[2]["content"] if m[1]["role"] == "user" else None
            self.assertEqual(m[2]["role"], "assistant")
            ask = m[2]["content"]
            self.assertFalse(ask.startswith("{"))
            for tok in ask.replace("?", " ").replace(".", " ").split():
                if any(ch.isdigit() for ch in tok):  # no invented ids/sizes/regions: digits only from the user's own words
                    self.assertIn(tok, m[1]["content"], r["id"])
            cl = [c for _, c in self.calls(r)]
            if not cl:
                continue
            # a call only after the user supplied the value: first call comes after a later user turn
            first_i = self.calls(r)[0][0]
            self.assertGreater(first_i, 3)
            # the first user turn lacks the value for the missing parameter
            tool = self.by[cl[0]["tool"]]
            def txt(v):
                return json.dumps(v, separators=(",", ":")) if isinstance(v, dict) else str(v)
            def present(v):
                return re.search(r"(?<![\w.-])" + re.escape(txt(v)) + r"(?![\w.-])", m[1]["content"])
            missing = [p for p in tool["parameters"]["required"] if not present(cl[0]["arguments"].get(p))]
            self.assertEqual(len(missing), 1, r["id"])

    def test_heldout(self):
        hs = set(self.held)
        self.assertTrue(hs)
        self.assertTrue(hs <= set(self.by))
        self.assertEqual(hs, {n for n in self.by if g.is_heldout(n)})
        with open(os.path.join(DATA, "tools_heldout.json")) as f:
            self.assertEqual(json.load(f), self.held)
        for r in self.recs:
            self.assertFalse(hs & set(r["tools"]))
            for _, c in self.calls(r):
                self.assertNotIn(c["tool"], hs)
            self.assertFalse(any(("tool:" + h) in r["facts"] for h in hs))

    def test_tool_result_summary_grounded(self):
        ds = [r for r in self.recs if r["pattern"] == "d"]
        self.assertGreater(len(ds), 300)
        for r in ds:
            m = r["messages"]
            idx = [i for i, x in enumerate(m) if x["role"] == "tool"]
            self.assertEqual(len(idx), 1)
            res = json.loads(m[idx[0]]["content"])
            self.assertEqual(m[idx[0] + 1]["role"], "assistant")
            summ = m[idx[0] + 1]["content"]
            for it in res.get("items", []):
                self.assertIn(it, summ)
            if res.get("name"):
                self.assertIn(res["name"], summ)


if __name__ == "__main__":
    unittest.main()
