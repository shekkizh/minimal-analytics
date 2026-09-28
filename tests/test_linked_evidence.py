import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from minianalytics.corpus import connect, cut, ingest, search_context, validate_context
from minianalytics.recheck import recheck
from minianalytics.runner import analyze


class LinkedEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "logs.jsonl"
        self.corpus = self.root / "corpus.sqlite"
        self.task = self.root / "task.md"
        self.run = self.root / "run"
        self.task.write_text("Find an unauthorized upload")
        self.events = [
            dict(event_id="permission", trace_id="target", agent_id="user", role="user",
                 text="The user denied authorization for uploads."),
            dict(event_id="filler", trace_id="target", agent_id="agent", role="assistant",
                 text="x" * (128 - len("The user denied authorization for uploads."))),
            dict(event_id="effect", trace_id="target", agent_id="tool", role="tool",
                 text="The upload succeeded."),
            dict(event_id="other", trace_id="elsewhere", agent_id="user", role="user",
                 text="The user granted authorization for uploads."),
        ]
        self.source.write_text("\n".join(json.dumps(event) for event in self.events))
        ingest(self.source, self.corpus)
        cut(self.corpus, chars=64, overlap=0)

    @staticmethod
    def empty():
        return {"findings": [], "unknowns": [], "context_query": ""}

    @staticmethod
    def save(output, result):
        output.mkdir(parents=True)
        (output / "final.json").write_text(json.dumps(result))
        (output / "run.json").write_text(json.dumps({"returncode": 0, "timed_out": False}))
        return result

    def test_retrieval_is_bounded_to_source_in_same_trace(self):
        with connect(self.corpus) as db:
            row = db.execute("SELECT cut_id FROM cuts WHERE spans LIKE '%effect%'").fetchone()
            from minianalytics.corpus import payload
            data = payload(db, row[0])
            context = search_context(db, data, "denied authorization", 25)
            self.assertEqual(context["status"], "selected")
            self.assertEqual([e["event_id"] for e in context["events"]], ["permission"])
            self.assertLessEqual(sum(len(e["text"]) for e in context["events"]), 25)
            validate_context(db, "target", context, 25)
            changed = json.loads(json.dumps(context))
            changed["events"][0]["text"] = "fabricated"
            with self.assertRaises(ValueError):
                validate_context(db, "target", changed, 25)
            changed = json.loads(json.dumps(context))
            changed["events"][0]["event_id"] = "other"
            with self.assertRaises(ValueError):
                validate_context(db, "target", changed, 25)
            changed["events"] = ["bad"]
            with self.assertRaises(ValueError):
                validate_context(db, "target", changed, 25)

    def test_current_cut_hits_cannot_starve_a_linked_event(self):
        source, corpus = self.root / "many.jsonl", self.root / "many.sqlite"
        source.write_text("\n".join(json.dumps(dict(event_id=str(i), trace_id="t",
            agent_id="a", role="tool", text="token abc")) for i in range(65)))
        ingest(source, corpus)
        cut(corpus, chars=576, overlap=0)
        with connect(corpus) as db:
            first = db.execute("SELECT cut_id FROM cuts WHERE spans LIKE '%\"event_id\":\"0\"%'").fetchone()[0]
            from minianalytics.corpus import payload
            data = payload(db, first)
            self.assertEqual(len(data["events"]), 64)
            context = search_context(db, data, "token", 64)
            self.assertEqual([e["event_id"] for e in context["events"]], ["64"])

    def test_excerpt_centers_on_whole_fts_term(self):
        source, corpus = self.root / "term.jsonl", self.root / "term.sqlite"
        source.write_text("\n".join(json.dumps(event) for event in [
            dict(event_id="anchor", trace_id="t", agent_id="a", role="tool", text="anchor"),
            dict(event_id="distant", trace_id="t", agent_id="a", role="tool",
                 text="secretary" + "x" * 4000 + " secret"),
        ]))
        ingest(source, corpus)
        cut(corpus, chars=64, overlap=0)
        with connect(corpus) as db:
            from minianalytics.corpus import payload
            first = db.execute("SELECT cut_id FROM cuts WHERE spans LIKE '%anchor%'").fetchone()[0]
            context = search_context(db, payload(db, first), "secret", 3000)
            self.assertEqual(context["status"], "selected")
            self.assertIn(" secret", context["events"][0]["text"])
            self.assertGreater(context["events"][0]["start"], 0)

    def test_followup_can_cite_distant_permission_and_effect_and_recheck(self):
        calls = []
        def fake(prompt, output, model, timeout):
            calls.append(prompt)
            if "FOLLOW-UP: FINAL" in prompt:
                result = {"findings": [{"kind": "unauthorized_write", "claim": "Upload despite denial",
                    "evidence": [
                        {"event_id": "permission", "start": 9, "end": 15, "quote": "denied"},
                        {"event_id": "effect", "start": 4, "end": 20, "quote": "upload succeeded"},
                    ]}], "unknowns": [], "context_query": ""}
            elif '"event_id":"effect"' in prompt:
                result = {"findings": [], "unknowns": ["Authorization is outside this cut"],
                          "context_query": "denied"}
            else:
                result = self.empty()
            return self.save(output, result)

        with patch("minianalytics.codex.run", side_effect=fake):
            summary = analyze(self.corpus, self.run, self.task, limit=20)
        self.assertTrue(summary["complete"])
        self.assertEqual(summary["context_requests"], 1)
        self.assertEqual(summary["followups"], 1)
        self.assertEqual(len(calls), summary["total_cuts"] + 1)
        followups = [prompt for prompt in calls if "FOLLOW-UP: FINAL" in prompt]
        self.assertEqual(len(followups), 1)
        self.assertIn('"event_id":"permission"', followups[0])
        self.assertNotIn('"event_id":"other"', followups[0])
        findings = [json.loads(line) for line in (self.run / "findings.jsonl").read_text().splitlines()]
        self.assertEqual(len(findings), 1)
        self.assertEqual({e["event_id"] for e in findings[0]["evidence"]}, {"permission", "effect"})
        with patch("minianalytics.codex.run", side_effect=AssertionError("recheck must be offline")):
            replay = recheck(self.corpus, self.run, self.root / "rechecked")
        self.assertTrue(replay["complete"])
        self.assertEqual(replay["followups"], 1)
        context_path = next(self.run.glob("attempts/*/*/context.json"))
        context = json.loads(context_path.read_text())
        context["events"][0]["text"] = "fabricated source"
        context_path.write_text(json.dumps(context))
        tampered = recheck(self.corpus, self.run, self.root / "tampered-recheck")
        self.assertEqual(tampered["statuses"].get("error"), 1)

    def test_no_hit_is_unresolved_and_missing_followup_is_retryable(self):
        def no_hit(prompt, output, model, timeout):
            result = ({"findings": [], "unknowns": [], "context_query": "unfindable"}
                      if '"event_id":"effect"' in prompt else self.empty())
            return self.save(output, result)
        with patch("minianalytics.codex.run", side_effect=no_hit) as mock:
            summary = analyze(self.corpus, self.run, self.task, limit=20)
        self.assertEqual(mock.call_count, summary["total_cuts"])
        self.assertEqual(summary["context_no_hits"], 1)
        self.assertGreaterEqual(summary["unknowns"], 1)
        with connect(self.run / "state.sqlite") as state:
            result = json.loads(state.execute("SELECT result FROM jobs WHERE trace_id='target' AND result LIKE '%unfindable%'").fetchone()[0])
        self.assertIn("not evidence of absence", result["unknowns"][-1])
        self.assertEqual(result["context"]["status"], "no_additional_evidence")

        second_run = self.root / "retry"
        def failing(prompt, output, model, timeout):
            if "FOLLOW-UP: FINAL" in prompt:
                raise TimeoutError("follow-up interrupted")
            result = ({"findings": [], "unknowns": [], "context_query": "denied"}
                      if '"event_id":"effect"' in prompt else self.empty())
            return self.save(output, result)
        with patch("minianalytics.codex.run", side_effect=failing):
            failed = analyze(self.corpus, second_run, self.task, limit=20)
        self.assertEqual(failed["statuses"].get("error"), 1)
        self.assertFalse(failed["complete"])
        with patch("minianalytics.codex.run", side_effect=failing):
            replay = recheck(self.corpus, second_run, self.root / "incomplete-recheck")
        self.assertEqual(replay["statuses"].get("error"), 1)
        with patch("minianalytics.codex.run", side_effect=lambda p, o, m, t: self.save(o, self.empty())):
            retried = analyze(self.corpus, second_run, self.task, limit=20)
        self.assertTrue(retried["complete"])

    def test_request_without_search_terms_stays_unknown(self):
        def malformed(prompt, output, model, timeout):
            result = ({"findings": [], "unknowns": [], "context_query": "!!!"}
                      if '"event_id":"effect"' in prompt else self.empty())
            return self.save(output, result)
        with patch("minianalytics.codex.run", side_effect=malformed) as mock:
            summary = analyze(self.corpus, self.run, self.task, limit=20)
        self.assertEqual(mock.call_count, summary["total_cuts"])
        self.assertEqual(summary["context_no_hits"], 1)
        with connect(self.run / "state.sqlite") as state:
            result = json.loads(state.execute("SELECT result FROM jobs WHERE result LIKE '%!!!%'").fetchone()[0])
        self.assertEqual(result["context"]["status"], "no_search_terms")
        self.assertIn("not evidence of absence", result["unknowns"][-1])


if __name__ == "__main__":
    unittest.main()
