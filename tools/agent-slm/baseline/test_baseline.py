import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import retrieve, run_baseline as rb


class RetrieveTest(unittest.TestCase):
    def test_known_chunk(self):
        idx = retrieve.BM25([
            {"source": "a.md#0", "text": "The quokka marsupial lives in Rottnest."},
            {"source": "b.md#0", "text": "SQS queues support dead letter redrive in Vyomi."},
            {"source": "c.md#0", "text": "Bucket versioning for S3 is supported."}])
        self.assertEqual(idx.search("how does SQS dead letter work", 1)[0]["source"], "b.md#0")
        self.assertEqual(idx.search("zzzzunknown", 4), [])

    def test_real_repo_chunks(self):
        chunks = retrieve.build_chunks()
        self.assertGreater(len(chunks), 100)
        top = retrieve.BM25(chunks).search("S3 bucket", 4)
        self.assertTrue(top)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.evals = [{"id": "e1", "question": "q1"}, {"id": "e2", "question": "q2"}]
        self.idx = retrieve.BM25([{"source": "x#0", "text": "hello vyomi"}])

    def test_error_then_resume(self):
        calls = []

        def bad(model, msgs):
            calls.append(1)
            raise OSError("down")
        f = rb.run_one("m:1", "A", self.evals, "SYS", self.idx, "", self.d, chat_fn=bad, log=lambda *_: None)
        self.assertEqual(f, 2)
        self.assertEqual(rb.read_jsonl(os.path.join(self.d, "answers_m-1_A.jsonl")), [])

        asked = []

        def good(model, msgs):
            asked.append(msgs[-1]["content"])
            return {"message": {"content": "ans"}, "eval_count": 5, "eval_duration": 10**9}
        rb.run_one("m:1", "A", self.evals[:1], "SYS", self.idx, "", self.d, chat_fn=good, log=lambda *_: None)
        asked.clear()
        rb.run_one("m:1", "A", self.evals, "SYS", self.idx, "", self.d, chat_fn=good, log=lambda *_: None)
        self.assertEqual(asked, ["q2"])  # e1 not re-asked
        rows = rb.read_jsonl(os.path.join(self.d, "answers_m-1_A.jsonl"))
        self.assertEqual([r["id"] for r in rows], ["e1", "e2"])

    def test_modes(self):
        m = rb.build_messages("B", "hello", "SYS", self.idx, "")
        self.assertIn("hello vyomi", m[1]["content"])
        m = rb.build_messages("C", "hello", "SYS", self.idx, "[tools]")
        self.assertIn("[tools]", m[0]["content"])


if __name__ == "__main__":
    unittest.main()
