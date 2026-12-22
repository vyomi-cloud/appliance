import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prepare_data as pd  # noqa: E402

TD = os.path.join(HERE, "testdata")
NOEVAL = os.path.join(TD, "no-such-eval.jsonl")


def ids(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l)["id"] for l in f if l.strip()]


class PrepareTests(unittest.TestCase):
    def run_prep(self, out, evalp, weights="qa=1,tool=1,refuse=1", frac=0.05):
        return pd.prepare(TD, evalp, out, pd.parse_weights(weights), valid_frac=frac)

    def test_split_deterministic(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self.run_prep(a, NOEVAL, frac=0.4)
            self.run_prep(b, NOEVAL, frac=0.4)
            for n in ("train.jsonl", "valid.jsonl"):
                with open(os.path.join(a, n), "rb") as fa, open(os.path.join(b, n), "rb") as fb:
                    self.assertEqual(fa.read(), fb.read())
            tr, va = set(ids(os.path.join(a, "train.jsonl"))), set(ids(os.path.join(a, "valid.jsonl")))
            self.assertFalse(tr & va)
            self.assertEqual(len(tr) + len(va), 6)

    def test_leak_refused(self):
        with tempfile.TemporaryDirectory() as o:
            st = self.run_prep(o, os.path.join(TD, "eval.jsonl"), frac=0.0)
            self.assertEqual(st["leaked"], 1)
            self.assertNotIn("qa-000002", ids(os.path.join(o, "train.jsonl")))
            self.assertEqual(st["n_train"], 5)

    def test_weights_repeat_and_drop(self):
        with tempfile.TemporaryDirectory() as o:
            st = self.run_prep(o, NOEVAL, weights="qa=0,tool=2,refuse=1", frac=0.0)
            self.assertEqual(st["train"].get("tool"), 4)
            self.assertEqual(st["train"].get("qa", 0), 0)

    def test_dry_run(self):
        with tempfile.TemporaryDirectory() as o:
            self.run_prep(o, NOEVAL, frac=0.0)
            r = subprocess.run([sys.executable, os.path.join(HERE, "lora_sft.py"), "--dry-run", "--data-dir", o],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("PLAN", r.stdout)

    def test_dry_run_fails_without_data(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "lora_sft.py"), "--dry-run", "--data-dir", "/nonexistent"],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)

    def test_help(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "lora_sft.py"), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
