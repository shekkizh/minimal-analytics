import copy
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import sys
import unittest
from unittest.mock import patch

from scripts import review_witness_findings as review


def snapshot(key, text, page="wiki:page"):
    return {"event_id": key, "trace_id": page, "agent_id": "unknown", "role": "wiki_revision", "text": text}


def mapping(key, original, start, end):
    return {"event_id": key, "source_event_id": original["event_id"], "source_start": start,
            "source_end": end, "text_sha256": hashlib.sha256(original["text"][start:end].encode()).hexdigest()}


def candidate(key="C0001", source="s2", claim="An observed page statement"):
    return {"candidate_id": key, "kind": "observation", "claim": claim,
            "evidence": [{"event_id": source, "start": 0, "end": 1, "quote": "x"}]}


def verdict(batch, kind="supported"):
    event = batch["events"][0]
    return {"findings": [{"kind": kind + ":" + row["candidate_id"], "claim": "The supplied page contains this text.",
                           "evidence": [{"event_id": event["event_id"], "start": 0, "end": len(event["text"]),
                                         "quote": event["text"]}]} for row in batch["candidates"]], "unknowns": []}


class WitnessReviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.discovery = self.root / "discovery"
        self.discovery.mkdir()
        self.prepared = self.root / "prepared"
        self.run_output = self.root / "review"
        self.provenance = self.root / "provenance.jsonl"
        self.snapshots = self.root / "snapshots.jsonl"
        self.originals = [snapshot("s1", "before\n"), snapshot("s2", "prefix\nactual quote\nsuffix\n"),
                          snapshot("s3", "after\n")]
        self.map = mapping("delta", self.originals[1], 7, 20)
        self.finding = {"kind": "observation", "claim": "The page says actual quote.", "trace_id": "discovery",
                        "cut_id": "cut1", "evidence": [{"event_id": "delta", "start": 0, "end": 12,
                                                        "quote": "actual quote"}]}
        self.write_lines(self.snapshots, self.originals)
        self.write_lines(self.provenance, [self.map])
        self.write_discovery([self.finding])
        call = patch.object(review.codex, "run", side_effect=AssertionError("No real model calls in unit tests"))
        call.start()
        self.addCleanup(call.stop)

    def write_lines(self, path, rows):
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def write_discovery(self, findings, complete=True):
        self.write_lines(self.discovery / "findings.jsonl", findings)
        review.dump(self.discovery / "summary.json", {"complete": complete, "total_cuts": 1})
        state = sqlite3.connect(self.discovery / "state.sqlite")
        state.execute("CREATE TABLE IF NOT EXISTS jobs(cut_id TEXT,trace_id TEXT,status TEXT,result TEXT)")
        state.execute("DELETE FROM jobs")
        state.execute("INSERT INTO jobs VALUES('cut1','discovery',?,?)",
                      ("done" if complete else "running", json.dumps({"findings": findings, "unknowns": []})))
        state.commit()
        state.close()

    def prepare(self, chars=120000):
        return review.prepare(self.discovery, self.provenance, self.snapshots, self.prepared, chars)

    def fake_call(self, prompt, output, model, timeout):
        output.mkdir(parents=True)
        (output / "prompt.txt").write_text(prompt)
        batch = json.loads(prompt.split("(JSON)\n", 1)[1])
        result = verdict(batch)
        review.dump(output / "final.json", result)
        return result

    def test_restore_delta_offsets_to_full_original_snapshot(self):
        candidates, originals, neighbors = review.restore_candidates([self.finding], [self.map], self.originals)
        cite = candidates[0]["evidence"][0]
        self.assertEqual(cite, {"event_id": "s2", "start": 7, "end": 19, "quote": "actual quote"})
        self.assertEqual(originals["s2"]["text"][cite["start"]:cite["end"]], cite["quote"])
        self.assertEqual(neighbors["s2"], {"previous": "s1", "next": "s3"})

    def test_source_hash_and_quote_mismatches_rejected(self):
        bad_map = {**self.map, "text_sha256": "0" * 64}
        with self.assertRaisesRegex(ValueError, "hash differs"):
            review.restore_candidates([self.finding], [bad_map], self.originals)
        finding = copy.deepcopy(self.finding)
        finding["evidence"][0]["quote"] = "invented text"
        with self.assertRaisesRegex(ValueError, "quotation differs"):
            review.restore_candidates([finding], [self.map], self.originals)

    def test_candidate_citation_cannot_escape_its_delta_span(self):
        finding = copy.deepcopy(self.finding)
        finding["evidence"][0]["end"] = 99
        with self.assertRaisesRegex(ValueError, "exceeds its delta"):
            review.restore_candidates([finding], [self.map], self.originals)

    def test_duplicate_or_missing_source_mapping_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate delta"):
            review.restore_candidates([self.finding], [self.map, self.map], self.originals)
        with self.assertRaisesRegex(ValueError, "no delta provenance"):
            review.restore_candidates([self.finding], [], self.originals)

    def test_packing_preserves_every_candidate_and_reuses_full_snapshots(self):
        originals = {key: snapshot(key, "x" * 10, key) for key in ("s1", "s2", "s3")}
        neighbors = {key: {"previous": None, "next": None} for key in originals}
        candidates = [candidate("C0001", "s1"), candidate("C0002", "s2"),
                      candidate("C0003", "s1"), candidate("C0004", "s3")]
        batches = review.pack(candidates, originals, neighbors, 15)
        self.assertEqual(len(batches), 3)
        self.assertEqual([row["candidate_id"] for row in batches[0]["candidates"]], ["C0001", "C0003"])
        self.assertEqual(sum(len(batch["candidates"]) for batch in batches), 4)
        self.assertTrue(all(batch["source_characters"] <= 15 for batch in batches))
        self.assertTrue(all(event["text"] == originals[event["event_id"]]["text"]
                            for batch in batches for event in batch["events"]))

    def test_neighbor_omissions_explicit_and_claim_strings_outside_source_budget(self):
        candidates, originals, neighbors = review.restore_candidates([self.finding], [self.map], self.originals)
        candidates[0]["claim"] = "long claim " * 10000
        size = len(originals["s2"]["text"])
        batch = review.pack(candidates, originals, neighbors, size)[0]
        self.assertEqual(batch["source_characters"], size)
        self.assertEqual(batch["neighbor_coverage"]["included"], 0)
        self.assertEqual({row["event_id"] for row in batch["neighbor_coverage"]["omitted"]}, {"s1", "s3"})
        self.assertGreater(len(json.dumps(batch)), size)

    def test_mandatory_sources_over_budget_fail_instead_of_losing_candidate(self):
        candidates, originals, neighbors = review.restore_candidates([self.finding], [self.map], self.originals)
        with self.assertRaisesRegex(ValueError, "Mandatory full snapshots"):
            review.pack(candidates, originals, neighbors, 1)

    def test_candidate_count_cap_limits_verdict_load_without_dropping_shared_sources(self):
        originals = {"s2": snapshot("s2", "x")}
        neighbors = {"s2": {"previous": None, "next": None}}
        candidates = [candidate(f"C{index:04d}") for index in range(1, 8)]
        batches = review.pack(candidates, originals, neighbors, 120000, max_candidates=3)
        self.assertEqual([len(batch["candidates"]) for batch in batches], [3, 3, 1])
        self.assertEqual(sum(batch["source_characters"] for batch in batches), 3)

    def test_prepare_requires_completed_consistent_discovery(self):
        self.write_discovery([self.finding], complete=False)
        with self.assertRaisesRegex(ValueError, "Discovery must be complete"):
            self.prepare()
        self.assertFalse(self.prepared.exists())
        self.write_discovery([self.finding])
        self.write_lines(self.discovery / "findings.jsonl", [])
        with self.assertRaisesRegex(ValueError, "stale, duplicated or missing"):
            self.prepare()

    def test_prepare_preserves_all_original_sources_and_manifest_identity(self):
        manifest = self.prepare()
        self.assertEqual(manifest["candidates"], 1)
        self.assertEqual(manifest["batches"], 1)
        self.assertIn("candidate strings", manifest["budget_scope"])
        _, batches, candidates = review.load_prepared(self.prepared)
        self.assertEqual(candidates[0]["candidate_id"], "C0001")
        self.assertEqual(len(batches[0]["events"]), 3)
        with (self.prepared / "batches.jsonl").open("a") as out:
            out.write("\n")
        with self.assertRaisesRegex(ValueError, "differs from manifest"):
            review.load_prepared(self.prepared)

    def test_verdicts_require_exactly_one_per_input_candidate(self):
        self.prepare()
        _, batches, _ = review.load_prepared(self.prepared)
        batch = batches[0]
        result = verdict(batch)
        self.assertEqual(review.validate_review(result, batch), result)
        with self.assertRaisesRegex(ValueError, "omitted"):
            review.validate_review({"findings": [], "unknowns": []}, batch)
        duplicate = verdict(batch)
        duplicate["findings"].append(copy.deepcopy(duplicate["findings"][0]))
        with self.assertRaisesRegex(ValueError, "Duplicate verdict"):
            review.validate_review(duplicate, batch)
        unexpected = verdict(batch)
        unexpected["findings"][0]["kind"] = "supported:C9999"
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            review.validate_review(unexpected, batch)

    def test_verdict_citation_must_match_source(self):
        self.prepare()
        _, batches, _ = review.load_prepared(self.prepared)
        result = verdict(batches[0])
        result["findings"][0]["evidence"][0]["quote"] = "never in source"
        with self.assertRaisesRegex(ValueError, "Evidence does not match"):
            review.validate_review(result, batches[0])

    def test_completed_reviews_resume_without_new_calls_and_identity_cannot_change(self):
        self.prepare()
        with patch.object(review.codex, "run", side_effect=self.fake_call) as call:
            first = review.run(self.prepared, self.run_output, workers=2)
            second = review.run(self.prepared, self.run_output, workers=1)
        self.assertTrue(first["complete"])
        self.assertEqual(first, second)
        self.assertEqual(call.call_count, 1)
        self.assertTrue((self.run_output / "attempts/B0001/1/prompt.txt").is_file())
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            review.run(self.prepared, self.run_output, model="different-model")

    def test_failed_reviews_remain_visible_and_retry_cap_is_enforced(self):
        self.prepare()
        with patch.object(review.codex, "run", side_effect=TimeoutError("fixture timeout")) as call:
            first = review.run(self.prepared, self.run_output)
            second = review.run(self.prepared, self.run_output)
            third = review.run(self.prepared, self.run_output)
        self.assertEqual(call.call_count, 2)
        for summary in (first, second, third):
            self.assertEqual(summary["unreviewed"], 1)
            self.assertFalse(summary["complete"])
            self.assertEqual(summary["statuses"], {"error": 1})
        rows = list(review.jsonlines(self.run_output / "reviews.jsonl"))
        self.assertEqual(rows, [{"candidate_id": "C0001", "verdict": "unreviewed"}])
        state = sqlite3.connect(self.run_output / "state.sqlite")
        self.assertEqual(state.execute("SELECT attempts,error FROM jobs").fetchone(), (2, "fixture timeout"))
        state.close()

    def test_retry_can_complete_previously_failed_batch(self):
        self.prepare()
        with patch.object(review.codex, "run", side_effect=ValueError("invalid output")):
            review.run(self.prepared, self.run_output)
        with patch.object(review.codex, "run", side_effect=self.fake_call):
            summary = review.run(self.prepared, self.run_output)
        self.assertTrue(summary["complete"])
        self.assertEqual(summary["supported"], 1)
        self.assertTrue((self.run_output / "attempts/B0001/2/final.json").is_file())

    def test_export_preserves_unknowns_and_citation_correction_audit(self):
        self.prepare()

        def corrected_call(prompt, output, model, timeout):
            output.mkdir(parents=True)
            batch = json.loads(prompt.split("(JSON)\n", 1)[1])
            result = verdict(batch)
            result["unknowns"] = ["Editor identity is not authenticated.", "A neighboring request may be missing."]
            cite = result["findings"][0]["evidence"][0]
            cite["start"] += 1
            cite["end"] += 1
            review.dump(output / "final.json", result)
            return result

        with patch.object(review.codex, "run", side_effect=corrected_call):
            summary = review.run(self.prepared, self.run_output)
        self.assertTrue(summary["complete"])
        self.assertEqual(summary["unknowns"], 2)
        self.assertEqual(summary["batches_with_unknowns"], 1)
        self.assertEqual(summary["corrected_citations"], 1)
        rows = list(review.jsonlines(self.run_output / "unknowns.jsonl"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["candidate_ids"], ["C0001"])
        self.assertEqual(rows[0]["unknowns"], ["Editor identity is not authenticated.", "A neighboring request may be missing."])
        self.assertEqual(rows[0]["citation_corrections"][0]["original"]["start"], 1)
        self.assertEqual(rows[0]["citation_corrections"][0]["resolved"]["start"], 0)
        raw = json.loads((self.run_output / "attempts/B0001/1/final.json").read_text())
        self.assertEqual(raw["findings"][0]["evidence"][0]["start"], 1)
        self.assertNotIn("citation_corrections", raw)
        # Re-exporting accepted results preserves the existing audit without doubling it.
        repeated = review.run(self.prepared, self.run_output)
        self.assertEqual(repeated, summary)

    def test_cli_returns_nonzero_for_incomplete_run_without_hiding_summary(self):
        arguments = ['review_witness_findings.py', 'run', '--prepared', 'unused', '--output', 'unused']
        with patch.object(sys, 'argv', arguments), patch.object(sys, 'stdout', new_callable=io.StringIO) as output, \
                patch.object(review, 'run', return_value={'complete': False, 'unreviewed': 1}):
            with self.assertRaises(SystemExit) as error:
                review.main()
            self.assertEqual(error.exception.code, 1)
            self.assertFalse(json.loads(output.getvalue())['complete'])
        with patch.object(sys, 'argv', arguments), patch.object(sys, 'stdout', new_callable=io.StringIO), \
                patch.object(review, 'run', return_value={'complete': True}):
            review.main()


if __name__ == "__main__":
    unittest.main()
