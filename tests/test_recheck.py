import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from minianalytics.corpus import ingest, cut
from minianalytics.runner import analyze
from minianalytics.recheck import recheck


class RecheckTests(unittest.TestCase):
    def test_recheck_uses_saved_outputs_and_keeps_failed_processes_failed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, corpus, task, run = [root / p for p in ("logs.jsonl", "c.sqlite", "task", "run")]
            source.write_text(json.dumps(dict(event_id="e",trace_id="t",agent_id="a",role="tool",text="uploaded")))
            task.write_text("Find uploads")
            ingest(source, corpus); cut(corpus)
            final = {"findings": [], "unknowns": ["Outcome 未知.\nNo response captured.", "Outcome 未知.\nNo response captured."]}
            def fake(prompt, output, model, timeout):
                output.mkdir(parents=True)
                (output / "final.json").write_text(json.dumps(final))
                (output / "run.json").write_text(json.dumps({"returncode": 0, "timed_out": False}))
                return final
            with patch("minianalytics.codex.run", side_effect=fake):
                analyze(corpus, run, task)
            original_unknowns = (run / "unknowns.jsonl").read_bytes()
            with patch("minianalytics.codex.run", side_effect=AssertionError("Recheck must not call a model")):
                result = recheck(corpus, run, root / "rechecked")
            self.assertEqual(result["new_model_calls"], 0)
            self.assertTrue(result["complete"])
            self.assertEqual(result["unknowns"], 2)
            self.assertEqual((root / "rechecked/unknowns.jsonl").read_bytes(), original_unknowns)
            self.assertEqual(json.loads(original_unknowns)["unknowns"], final["unknowns"])
            for p in run.glob("attempts/*/*/run.json"):
                p.write_text(json.dumps({"returncode": 1, "timed_out": False}))
            result = recheck(corpus, run, root / "failed")
            self.assertEqual(result["statuses"], {"error": 1})
            self.assertEqual(result["unknowns"], 0)
            self.assertEqual((root / "failed/unknowns.jsonl").read_bytes(), b"")
            self.assertEqual((run / "unknowns.jsonl").read_bytes(), original_unknowns)
