import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from minianalytics.corpus import connect, cut, ingest
from minianalytics.runner import analyze, completed_traces


class RunnerTests(unittest.TestCase):
    def test_resume_partial_coverage_and_configuration_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, corpus, output, task = [root / p for p in ("logs.jsonl", "c.sqlite", "run", "task.md")]
            source.write_text("\n".join(json.dumps(dict(event_id=f"e{i}",trace_id=f"t{i}",agent_id="a",role="tool",text="success")) for i in range(3)))
            task.write_text("Find evidence")
            ingest(source, corpus)
            cut(corpus)
            with patch("minianalytics.codex.run", return_value={"findings": [], "unknowns": []}) as mock:
                first = analyze(corpus, output, task, limit=1)
                self.assertEqual(first["done"], 1)
                self.assertEqual(first["not_attempted"], 2)
                self.assertFalse(first["complete"])
                self.assertEqual(len(completed_traces(corpus, output)), 1)
                second = analyze(corpus, output, task, limit=10)
                self.assertTrue(second["complete"])
                self.assertEqual(mock.call_count, 3)
                analyze(corpus, output, task, limit=10)
                self.assertEqual(mock.call_count, 3)
                other = root / "other.sqlite"
                source.write_text(source.read_text().replace("success", "failure"))
                ingest(source, other); cut(other)
                with self.assertRaises(ValueError):
                    completed_traces(other, output)
                task.write_text("different question")
                with self.assertRaises(ValueError):
                    analyze(corpus, output, task)

    def test_hallucinated_citation_remains_error_and_can_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, corpus, output, task = [root / p for p in ("logs.jsonl", "c.sqlite", "run", "task.md")]
            source.write_text(json.dumps(dict(event_id="e",trace_id="t",agent_id="a",role="tool",text="success")))
            task.write_text("Find evidence")
            ingest(source, corpus); cut(corpus)
            bad = {"findings": [{"kind": "bad", "claim": "bad", "evidence": [{"event_id": "e", "start": 0, "end": 3, "quote": "bad"}]}], "unknowns": []}
            with patch("minianalytics.codex.run", return_value=bad):
                result = analyze(corpus, output, task)
            self.assertEqual(result["statuses"], {"error": 1})
            self.assertEqual(completed_traces(corpus, output), set())
            with patch("minianalytics.codex.run", return_value={"findings": [], "unknowns": []}):
                result = analyze(corpus, output, task)
            self.assertTrue(result["complete"])

    def test_lock_precedes_config_and_state_initialization(self):
        import fcntl
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, corpus, output, task = [root / p for p in ("logs.jsonl", "c.sqlite", "run", "task.md")]
            source.write_text(json.dumps(dict(event_id="e", trace_id="t", agent_id="a", role="tool", text="success")))
            task.write_text("Find evidence")
            ingest(source, corpus); cut(corpus)
            output.mkdir()
            with (output / ".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    analyze(corpus, output, task)
                self.assertFalse((output / "config.json").exists())
                self.assertFalse((output / "state.sqlite").exists())
            with patch("minianalytics.codex.run", return_value={"findings": [], "unknowns": []}):
                analyze(corpus, output, task)
            original = (output / "config.json").read_bytes()
            task.write_text("A competing experiment")
            with (output / ".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    analyze(corpus, output, task)
            self.assertEqual((output / "config.json").read_bytes(), original)

    def test_failures_do_not_starve_unseen_or_interrupted_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, corpus, output, task = [root / p for p in ("logs.jsonl", "c.sqlite", "run", "task.md")]
            source.write_text("\n".join(json.dumps(dict(event_id=f"e{i}", trace_id=f"t{i}", agent_id="a", role="tool", text="success")) for i in range(3)))
            task.write_text("Find evidence")
            ingest(source, corpus); cut(corpus)
            with patch("minianalytics.codex.run", side_effect=RuntimeError("permanent failure")):
                first = analyze(corpus, output, task, limit=1)
            self.assertEqual(first["statuses"], {"error": 1})
            # Simulate a second job interrupted by an earlier orchestrator crash.
            with connect(corpus) as db, connect(output / "state.sqlite") as state:
                interrupted = db.execute("SELECT cut_id FROM cuts WHERE trace_id='t1'").fetchone()[0]
                state.execute("INSERT INTO jobs VALUES(?, 't1', 'running', 1, NULL, NULL, NULL)", (interrupted,))
            with patch("minianalytics.codex.run", return_value={"findings": [], "unknowns": []}) as mock:
                second = analyze(corpus, output, task, limit=1)
                self.assertEqual(second["statuses"], {"done": 1, "error": 1})
                self.assertIn('"trace_id":"t1"', mock.call_args.args[0])
                third = analyze(corpus, output, task, limit=1)
                self.assertEqual(third["statuses"], {"done": 2, "error": 1})
                self.assertIn('"trace_id":"t2"', mock.call_args.args[0])
                fourth = analyze(corpus, output, task, limit=1)
                self.assertTrue(fourth["complete"])
                self.assertIn('"trace_id":"t0"', mock.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
