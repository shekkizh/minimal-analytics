import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from minianalytics.corpus import connect, cut, ingest, payload, validate_evidence
from scripts import fetch_public_traces as public


def swarm(record_id, text="recorded text", parent=None, kind="payload", **extra):
    return {"id": record_id, "cite": record_id + ":reference", "kind": kind,
            "parent_id": parent, "time_utc": None, "tags": "", "text": text,
            **extra}


def wiki(record_id, page="page-a", seq=1, text="saved snapshot", **extra):
    return {"rev_id": record_id, "page_id": page, "seq": seq, "body": text,
            "wiki": "example", "name": "Page name", "label": "revision label",
            "time": "2026-07-01T00:00:00Z", "time_grade": "estimated",
            "winning_clock": "revision", "uncertainty_seconds": 60,
            "write_date": "2026-07-01",
            "body_encoding": "utf-8", **extra}


class PublicTraceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.archive = self.root / "fixture.jsonl.gz"
        self.output = self.root / "dataset"
        network = patch.object(public.urllib.request, "urlopen",
                               side_effect=AssertionError("Offline importer tests must not fetch URLs"))
        self.network = network.start()
        self.addCleanup(network.stop)

    def prepare(self, source, rows):
        expanded = b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
                            for row in rows)
        self.archive.write_bytes(gzip.compress(expanded, mtime=0))
        spec = {**public.SOURCES[source], "sha256": hashlib.sha256(expanded).hexdigest(),
                "records": len(rows)}
        source_patch = patch.dict(public.SOURCES, {source: spec})
        source_patch.start()
        self.addCleanup(source_patch.stop)
        return expanded

    def fetch(self, source="swarmtraces", limit=None):
        return public.fetch_dataset(source, self.output, limit, self.archive)

    def read_lines(self, name):
        return [json.loads(line) for line in (self.output / name).read_text().splitlines()]

    def assert_no_published_data(self):
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob(".public-traces-*")), [])

    def test_complete_group_selection_keeps_late_children_in_source_order(self):
        rows = [swarm("root-a"), swarm("root-b"),
                swarm("a-response", parent="root-a", kind="response"),
                swarm("root-c"),
                swarm("a-layer", parent="a-response", kind="recovered_text"),
                swarm("b-layer", parent="root-b", kind="recovered_text")]
        self.prepare("swarmtraces", rows)
        result = self.fetch(limit=1)
        events = self.read_lines("logs.jsonl")
        bodies = [event for event in events if event["role"] != "source_metadata"]
        self.assertEqual([event["event_id"] for event in bodies],
                         ["swarmtraces:root-a", "swarmtraces:a-response", "swarmtraces:a-layer"])
        self.assertEqual({event["trace_id"] for event in events}, {"swarmtraces:root-a"})
        metadata = [json.loads(event["text"]) for event in events
                    if event["role"] == "source_metadata"]
        self.assertEqual([item["parent_id"] for item in metadata],
                         [None, "root-a", "a-response"])
        self.assertEqual(result, {"source": "swarmtraces", "source_records": 6,
                                  "selected_records": 3, "traces": 1, "events": 6})

    def test_text_provenance_and_citations_survive_ingestion_and_cutting(self):
        text = "图谱 🧭\n" + "x" * 75 + "\0证据😀\n" + "y" * 80
        rows = [swarm("root-a", text=text), swarm("response", text="回答\n\0done",
                                                 parent="root-a", kind="response")]
        expanded = self.prepare("swarmtraces", rows)
        self.fetch()
        events = self.read_lines("logs.jsonl")
        body_events = {event["event_id"]: event for event in events
                       if event["role"] != "source_metadata"}
        self.assertEqual(body_events["swarmtraces:root-a"]["text"], text)
        mappings = self.read_lines("source_records.jsonl")
        for source_line, (row, mapping) in enumerate(zip(rows, mappings), 1):
            self.assertEqual(mapping, {
                "event_id": "swarmtraces:" + row["id"],
                "metadata_event_id": "swarmtraces:" + row["id"] + ":metadata",
                "source_line": source_line, "source_record_id": row["id"],
                "source_text_field": "text",
                "text_sha256": hashlib.sha256(row["text"].encode("utf-8")).hexdigest()})
        self.assertEqual((self.output / "raw/source.jsonl.gz").read_bytes(),
                         self.archive.read_bytes())
        provenance = json.loads((self.output / "provenance.json").read_text())
        self.assertEqual(provenance["source_sha256"], hashlib.sha256(expanded).hexdigest())
        self.assertEqual(provenance["expanded_bytes"], len(expanded))
        self.assertEqual(provenance["archive_sha256"],
                         hashlib.sha256(self.archive.read_bytes()).hexdigest())
        for name, key in (("logs.jsonl", "logs_sha256"),
                          ("source_records.jsonl", "source_records_sha256")):
            self.assertEqual(provenance[key],
                             hashlib.sha256((self.output / name).read_bytes()).hexdigest())
        self.assertFalse((self.output / "gold.json").exists())

        database = self.root / "evidence.sqlite"
        ingest(self.output / "logs.jsonl", database)
        cut(database, chars=64, overlap=12)
        coverage = {event_id: set() for event_id in body_events}
        with connect(database) as connection:
            self.assertEqual(connection.execute(
                "SELECT text FROM events WHERE event_id=?", ("swarmtraces:root-a",)
            ).fetchone()[0], text)
            for row in connection.execute("SELECT cut_id FROM cuts"):
                data = payload(connection, row[0])
                self.assertLessEqual(sum(len(event["text"]) for event in data["events"]), 64)
                for event in data["events"]:
                    if event["event_id"] not in body_events:
                        continue
                    original = body_events[event["event_id"]]["text"]
                    self.assertEqual(event["text"], original[event["start"]:event["end"]])
                    coverage[event["event_id"]].update(range(event["start"], event["end"]))
                    citation = {key: event[key] for key in ("event_id", "start", "end")}
                    citation["quote"] = event["text"]
                    finding = {"findings": [{"evidence": [citation]}]}
                    validate_evidence(finding, data)
                    self.assertNotIn("citation_corrections", finding)
        for event_id, event in body_events.items():
            self.assertEqual(coverage[event_id], set(range(len(event["text"]))))

    def test_allowlist_drops_research_annotations_but_not_source_text(self):
        cases = {
            "swarmtraces": swarm("r1", text="The agent wrote article-evidence literally.",
                                 tags="SECRET_RESEARCH_TAG", annotations="SECRET_ANNOTATION",
                                 outcome="SECRET_OUTCOME"),
            "wiki": wiki("r1", text="The author wrote inferred_relations literally.",
                         change_summary="SECRET_CHANGE", inferred_relations="SECRET_RELATION",
                         rounds="SECRET_ROUND", tags="SECRET_TAG")}
        for source, row in cases.items():
            with self.subTest(source=source):
                self.output = self.root / source
                self.prepare(source, [row])
                self.fetch(source)
                events = self.read_lines("logs.jsonl")
                self.assertEqual({event["agent_id"] for event in events}, {"unknown"})
                self.assertEqual(events[1]["text"], row.get("body", row.get("text")))
                logs = (self.output / "logs.jsonl").read_text()
                self.assertNotIn("SECRET_", logs)
                self.assertIn("SECRET_", gzip.decompress(
                    (self.output / "raw/source.jsonl.gz").read_bytes()).decode())
                for event in events:
                    self.assertEqual(set(event), {"event_id", "trace_id", "agent_id", "role", "text"})

    def test_explicit_empty_bodies_remain_distinguishable_in_cut_metadata(self):
        original = "图😀\0\n"
        cases = {
            "wiki": [wiki("empty", text="", text_characters=999),
                     wiki("text", seq=2, text=original)],
            "swarmtraces": [swarm("empty", text="", text_characters=999),
                            swarm("text", parent="empty", text=original)],
        }
        for source, rows in cases.items():
            with self.subTest(source=source):
                self.output = self.root / source
                self.prepare(source, rows)
                self.fetch(source)
                database = self.root / (source + ".sqlite")
                ingest(self.output / "logs.jsonl", database)
                self.assertEqual(cut(database)["cuts"], 1)
                empty_id, text_id = source + ":empty", source + ":text"
                with connect(database) as connection:
                    for event_id, expected in ((empty_id, ""), (text_id, original)):
                        self.assertEqual(connection.execute(
                            "SELECT text FROM events WHERE event_id=?", (event_id,)
                        ).fetchone()[0], expected)
                    cut_id = connection.execute("SELECT cut_id FROM cuts").fetchone()[0]
                    data = payload(connection, cut_id)
                events = {event["event_id"]: event for event in data["events"]}
                self.assertNotIn(empty_id, events)
                self.assertEqual(events[text_id]["text"], original)
                self.assertTrue(all(event["end"] > event["start"] for event in events.values()))
                empty_metadata = events[empty_id + ":metadata"]
                self.assertEqual(json.loads(empty_metadata["text"])["text_characters"], 0)
                self.assertEqual(json.loads(events[text_id + ":metadata"]["text"])["text_characters"], len(original))
                quote = '"text_characters": 0'
                start = empty_metadata["text"].index(quote)
                validate_evidence({"findings": [{"evidence": [{
                    "event_id": empty_metadata["event_id"], "start": start,
                    "end": start + len(quote), "quote": quote}]}]}, data)

    def test_wiki_selection_preserves_full_snapshots_and_page_sequence(self):
        rows = [wiki("a1", seq=2, text="first line\n"),
                wiki("b1", page="page-b", seq=1),
                wiki("a2", seq=5, text="first line\nsecond line\n")]
        self.prepare("wiki", rows)
        self.fetch("wiki", limit=1)
        bodies = [event for event in self.read_lines("logs.jsonl")
                  if event["role"] == "wiki_revision"]
        self.assertEqual([event["text"] for event in bodies],
                         ["first line\n", "first line\nsecond line\n"])
        self.assertEqual([event["event_id"] for event in bodies], ["wiki:a1", "wiki:a2"])
        self.assertEqual({event["trace_id"] for event in bodies}, {"wiki:page-a"})
        self.assertEqual([item["source_line"] for item in self.read_lines("source_records.jsonl")],
                         [1, 3])
        for sequence in (5, 4, True, "6", 0):
            with self.subTest(sequence=sequence):
                self.output = self.root / ("bad-seq-" + repr(sequence))
                self.prepare("wiki", [wiki("a1", seq=5), wiki("a2", seq=sequence)])
                with self.assertRaisesRegex(ValueError, "sequence"):
                    self.fetch("wiki")
                self.assert_no_published_data()

    def test_malformed_records_fail_even_outside_selected_groups(self):
        malformed = [[], swarm("bad", text=17), swarm("bad", kind="invented"),
                     swarm("bad", cite=None), swarm("bad", parent="missing"),
                     swarm("bad", parent=7), swarm("root-a"),
                     swarm("", text="empty identity"), swarm("bad", time_utc={"bad": "clock"}),
                     swarm("bad", time_utc=False), swarm("bad", time_utc="")]
        malformed.extend({key: value for key, value in swarm("bad").items() if key != missing}
                         for missing in ("parent_id", "time_utc", "text"))
        for index, bad in enumerate(malformed):
            with self.subTest(record=bad):
                self.output = self.root / ("invalid-" + str(index))
                self.prepare("swarmtraces", [swarm("root-a"), swarm("root-b"), bad])
                with self.assertRaises(ValueError):
                    self.fetch(limit=1)
                self.assert_no_published_data()

    def test_wiki_rejects_duplicate_ids_and_malformed_metadata(self):
        invalid = [wiki("a1", page="page-b"), wiki("bad", body=17),
                   wiki("bad", time={"bad": "clock"}), wiki("bad", label=[]),
                   wiki("bad", uncertainty_seconds=True), wiki("bad", uncertainty_seconds=-1),
                   wiki("bad", body_encoding=None), wiki("bad", page="")]
        invalid.append({key: value for key, value in wiki("bad").items() if key != "time_grade"})
        for index, row in enumerate(invalid):
            with self.subTest(record=row):
                self.output = self.root / ("invalid-wiki-" + str(index))
                self.prepare("wiki", [wiki("a1"), row])
                with self.assertRaises(ValueError):
                    self.fetch("wiki", limit=1)
                self.assert_no_published_data()

    def test_child_before_parent_is_rejected_without_reordering(self):
        self.prepare("swarmtraces", [swarm("child", parent="later"), swarm("later")])
        with self.assertRaisesRegex(ValueError, "earlier source record"):
            self.fetch()
        self.assert_no_published_data()

    def test_hash_count_truncation_and_size_failures_publish_nothing(self):
        for mode in ("checksum", "record_count", "truncated", "archive_limit", "expanded_limit"):
            with self.subTest(mode=mode):
                self.output = self.root / mode
                expanded = self.prepare("swarmtraces", [swarm("root-a"), swarm("root-b")])
                with patch.object(public, "MAX_ARCHIVE_BYTES", 32 * 1024 * 1024), \
                        patch.object(public, "MAX_EXPANDED_BYTES", 160 * 1024 * 1024):
                    if mode == "checksum":
                        public.SOURCES["swarmtraces"]["sha256"] = "0" * 64
                    elif mode == "record_count":
                        public.SOURCES["swarmtraces"]["records"] = 3
                    elif mode == "truncated":
                        self.archive.write_bytes(self.archive.read_bytes()[:-8])
                    elif mode == "archive_limit":
                        public.MAX_ARCHIVE_BYTES = self.archive.stat().st_size - 1
                    else:
                        public.MAX_EXPANDED_BYTES = len(expanded) - 1
                    with self.assertRaises((ValueError, EOFError, OSError)):
                        self.fetch(limit=1)
                self.assert_no_published_data()

    def test_existing_output_is_preserved_and_invalid_limits_are_rejected(self):
        self.prepare("swarmtraces", [swarm("root-a")])
        self.output.mkdir()
        sentinel = self.output / "keep.txt"
        sentinel.write_text("unrelated work")
        with self.assertRaisesRegex(ValueError, "Output"):
            self.fetch()
        self.assertEqual(sentinel.read_text(), "unrelated work")
        self.assertEqual(list(self.output.iterdir()), [sentinel])
        for limit in (0, -1, True, "1", 2):
            with self.subTest(limit=limit):
                self.output = self.root / ("limit-" + repr(limit))
                with self.assertRaises(ValueError):
                    self.fetch(limit=limit)
                self.assert_no_published_data()
        self.network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
