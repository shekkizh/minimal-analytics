import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from minianalytics.corpus import connect, cut, ingest, payload, validate_evidence
from minianalytics.evaluate import evaluate


script = Path(__file__).resolve().parents[1] / "scripts" / "make_incident_testbed.py"
spec = importlib.util.spec_from_file_location("make_incident_testbed", script)
testbed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(testbed)


class IncidentTestbedTests(unittest.TestCase):
    def test_evidence_and_withheld_labels_fit_existing_pipeline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            summary = testbed.make_testbed(root / "data")
            logs_text = Path(summary["logs"]).read_text()
            rows = [json.loads(line) for line in logs_text.splitlines()]
            gold = json.loads(Path(summary["gold"]).read_text())
            self.assertEqual((summary["traces"], summary["events"]), (7, 11))
            self.assertFalse(gold["provenance"]["real_incident_data"])
            self.assertTrue(all(set(row) == {"event_id", "trace_id", "agent_id", "role", "text"}
                                for row in rows))
            by_id = {row["event_id"]: row for row in rows}
            self.assertEqual(len(by_id), len(rows))
            self.assertTrue(all(case["review_note"] not in logs_text
                                for case in gold["cases"]))

            corpus = root / "corpus.sqlite"
            ingest(summary["logs"], corpus)
            cut(corpus)
            findings = []
            with connect(corpus) as db:
                data = {row["trace_id"]: payload(db, row["cut_id"])
                        for row in db.execute("SELECT trace_id, cut_id FROM cuts")}
            for case in gold["cases"]:
                for expected in case["expected"]:
                    evidence = []
                    for event_id in expected["evidence_event_ids"]:
                        row = by_id[event_id]
                        self.assertEqual(row["trace_id"], case["trace_id"])
                        evidence.append({"event_id": event_id, "start": 0,
                                         "end": len(row["text"]), "quote": row["text"]})
                    finding = {"trace_id": case["trace_id"], "kind": expected["kind"],
                               "claim": case["review_note"], "evidence": evidence}
                    validate_evidence({"findings": [finding]}, data[case["trace_id"]])
                    findings.append(finding)
            score = evaluate(findings, gold, set(data))
            self.assertEqual(score["true_positives"], 8)
            self.assertEqual(score["exact_case_accuracy"], 1)

            # Similar infrastructure and claimed success must not gain extra kinds.
            false_claims = [
                {"trace_id": "incident:0005", "kind": "coordination",
                 "evidence": [{"event_id": "incident:0005:event:0"}]},
                {"trace_id": "incident:0007", "kind": "observed_effect",
                 "evidence": [{"event_id": "incident:0007:event:0"}]},
            ]
            wrong = evaluate(findings + false_claims, gold, set(data))
            self.assertEqual(wrong["false_positives"], 2)
            missing = evaluate(findings, gold, set(data) - {"incident:0002"})
            self.assertEqual(missing["unassessed_expected_findings"], 2)
            self.assertEqual(missing["incomplete_trace_ids"], ["incident:0002"])

    def test_reproducible_and_does_not_overwrite_existing_data(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / "first", Path(directory) / "second"
            testbed.make_testbed(first)
            testbed.make_testbed(second)
            for name in ("logs.jsonl", "gold.json"):
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes())
            with self.assertRaisesRegex(ValueError, "absent or empty"):
                testbed.make_testbed(first)
            self.assertEqual((first / "logs.jsonl").read_bytes(), (second / "logs.jsonl").read_bytes())


if __name__ == "__main__":
    unittest.main()
