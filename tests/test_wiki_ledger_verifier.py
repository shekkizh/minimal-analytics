import gzip
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from scripts.study_wiki import benchmark, validate
from scripts.verify_wiki_ledger import verify


class WikiLedgerVerifierTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        rows = [{"rev_id": "dse~Target@1", "page_id": "dse/Target", "name": "Target", "wiki": "dse",
                 "seq": 1, "label": "A", "body": "source evidence", "time": "2026-06-20T00:00:00Z", "uncertainty_seconds": 1},
                {"rev_id": "dse~Origin@1", "page_id": "dse/Origin", "name": "Origin", "wiki": "dse",
                 "seq": 1, "label": "A", "body": "Target reference", "time": "2026-06-20T00:00:10Z", "uncertainty_seconds": 1}]
        raw = "".join(json.dumps(row) + "\n" for row in rows).encode()
        (self.root / "revisions.jsonl.gz").write_bytes(gzip.compress(raw))
        validate(rows)
        stream = io.StringIO()
        metrics = benchmark(rows, case_stream=stream)
        self.ledger = self.root / "cases.jsonl"
        self.ledger.write_text(stream.getvalue())
        self.expected = self.root / "expected.json"
        self.result = {"retrieval": metrics, "input_sha256": {"revisions.jsonl": hashlib.sha256(raw).hexdigest()}}
        self.refresh_hash()

    def refresh_hash(self):
        self.result["case_ledger_sha256"] = hashlib.sha256(self.ledger.read_bytes()).hexdigest()
        self.expected.write_text(json.dumps(self.result))

    def test_independent_verifier_accepts_complete_ledger(self):
        report = verify(self.root, self.ledger, self.expected)
        self.assertEqual(report["verified_anchors"], 2)
        self.assertEqual(report["violations"]["metric_mismatches"], 0)

    def test_corrupt_bounds_and_missing_anchors_are_rejected(self):
        original = self.ledger.read_text()
        cases = [json.loads(line) for line in original.splitlines()]
        cases[1]["selected"]["linked"][0]["end"] = 1000
        self.ledger.write_text("".join(json.dumps(case) + "\n" for case in cases))
        self.refresh_hash()
        with self.assertRaisesRegex(ValueError, "source bounds"):
            verify(self.root, self.ledger, self.expected)
        self.ledger.write_text(original.splitlines()[0] + "\n")
        self.refresh_hash()
        with self.assertRaisesRegex(ValueError, "every source revision"):
            verify(self.root, self.ledger, self.expected)


if __name__ == "__main__":
    unittest.main()
