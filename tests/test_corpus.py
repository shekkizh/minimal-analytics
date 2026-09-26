import json
import tempfile
import unittest
from pathlib import Path

from minianalytics.corpus import connect, cut, ingest, payload, validate_evidence


class CorpusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source, self.db = self.root / "logs.jsonl", self.root / "corpus.sqlite"

    def write(self, events):
        self.source.write_text("\n".join(json.dumps(dict(event_id=str(i), trace_id=t, agent_id="a", role="assistant", text=text)) for i, (t, text) in enumerate(events)))

    def test_cuts_cover_every_character_and_never_mix_traces(self):
        texts = [("a", "å😀" * 90), ("b", "b" * 131), ("a", "end\0" * 23)]
        self.write(texts)
        ingest(self.source, self.db)
        cut(self.db, chars=64, overlap=9)
        covered = {str(i): set() for i in range(len(texts))}
        with connect(self.db) as db:
            for row in db.execute("SELECT cut_id FROM cuts"):
                data = payload(db, row[0])
                self.assertLessEqual(sum(len(e["text"]) for e in data["events"]), 64)
                for event in data["events"]:
                    index = int(event["event_id"])
                    self.assertEqual(texts[index][0], data["trace_id"])
                    self.assertEqual(texts[index][1][event["start"]:event["end"]], event["text"])
                    covered[event["event_id"]].update(range(event["start"], event["end"]))
            first = [r[0] for r in db.execute("SELECT cut_id FROM cuts ORDER BY cut_id")]
        cut(self.db, chars=64, overlap=9)
        with connect(self.db) as db:
            self.assertEqual(first, [r[0] for r in db.execute("SELECT cut_id FROM cuts ORDER BY cut_id")])
        for i, (_, text) in enumerate(texts):
            self.assertEqual(covered[str(i)], set(range(len(text))))

    def test_failed_import_does_not_leave_partial_corpus(self):
        self.source.write_text('{"event_id":"bad"}\n')
        with self.assertRaises(ValueError):
            ingest(self.source, self.db)
        self.assertFalse(self.db.exists())

    def test_quote_crossing_overlap_boundary_is_valid(self):
        self.write([("a", "a" * 55 + "DECISIVE_PIECE" + "b" * 80)])
        ingest(self.source, self.db)
        cut(self.db, chars=64, overlap=9)
        with connect(self.db) as db:
            for row in db.execute("SELECT cut_id FROM cuts"):
                data = payload(db, row[0])
                if any(e["start"] == 55 for e in data["events"]):
                    validate_evidence({"findings": [{"evidence": [{"event_id": "0", "start": 55,
                        "end": 69, "quote": "DECISIVE_PIECE"}]}]}, data)
                    break
            else:
                self.fail("No overlap cut")

    def test_duplicate_ids_rejected(self):
        self.write([("a", "x")])
        line = self.source.read_text()
        self.source.write_text(line + "\n" + line)
        with self.assertRaises(Exception):
            ingest(self.source, self.db)
        self.assertFalse(self.db.exists())

    def test_citations_must_be_exact_and_inside_supplied_cut(self):
        data = {"events": [{"event_id": "e", "start": 10, "end": 13, "text": "abc"}]}
        good = {"findings": [{"evidence": [{"event_id": "e", "start": 10, "end": 12, "quote": "ab"}]}]}
        validate_evidence(good, data)
        good["findings"][0]["evidence"][0]["quote"] = "ac"
        with self.assertRaises(ValueError):
            validate_evidence(good, data)

    def test_unique_verbatim_quote_corrects_offsets_with_audit(self):
        data = {"events": [{"event_id": "e", "start": 40, "end": 48, "text": "å😀unique"}]}
        result = {"findings": [{"evidence": [{"event_id": "e", "start": 41, "end": 47, "quote": "unique"}]}]}
        validate_evidence(result, data)
        self.assertEqual(result["findings"][0]["evidence"][0],
                         {"event_id": "e", "start": 42, "end": 48, "quote": "unique"})
        self.assertEqual(result["citation_corrections"], [{
            "original": {"event_id": "e", "start": 41, "end": 47},
            "resolved": {"event_id": "e", "start": 42, "end": 48},
        }])
        validate_evidence(result, data)
        self.assertEqual(len(result["citation_corrections"]), 1)

    def test_ambiguous_mismatched_quote_rejected_including_overlapping_matches(self):
        for text, quote in (("same same", "same"), ("aaa", "aa")):
            with self.subTest(text=text):
                data = {"events": [{"event_id": "e", "start": 10, "end": 10 + len(text), "text": text}]}
                result = {"findings": [{"evidence": [{"event_id": "e", "start": 0, "end": len(quote), "quote": quote}]}]}
                with self.assertRaisesRegex(ValueError, "Ambiguous"):
                    validate_evidence(result, data)
                self.assertNotIn("citation_corrections", result)

    def test_correct_offsets_remain_valid_when_quote_repeats(self):
        data = {"events": [{"event_id": "e", "start": 10, "end": 19, "text": "same same"}]}
        result = {"findings": [{"evidence": [{"event_id": "e", "start": 15, "end": 19, "quote": "same"}]}]}
        validate_evidence(result, data)
        self.assertNotIn("citation_corrections", result)

    def test_offset_correction_cannot_borrow_a_different_event(self):
        data = {"events": [{"event_id": "other", "start": 0, "end": 6, "text": "unique"}]}
        result = {"findings": [{"evidence": [{"event_id": "e", "start": 1, "end": 7, "quote": "unique"}]}]}
        with self.assertRaises(ValueError):
            validate_evidence(result, data)


if __name__ == "__main__":
    unittest.main()
