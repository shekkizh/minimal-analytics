import gzip
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from scripts import fetch_public_traces as public
from scripts import fetch_witness_archive as fetcher
from scripts import import_wiki_archive as importer


def revision(seq, body, page="wiki/page", **extra):
    return {"rev_id": f"{page}@{seq}", "page_id": page, "seq": seq, "body": body,
            "body_len": len(body), "body_sha256": hashlib.sha256(body.encode("latin1")).hexdigest(),
            "wiki": "wiki", "name": page.split("/")[1], "label": "unverified author label",
            "time": f"2026-06-01T00:00:{seq:02d}Z", "time_grade": "reqlog",
            "winning_clock": "revision", "write_date": "2026-06-01", "uncertainty_seconds": 1,
            "body_encoding": "ascii", "diff_base": f"{page}@{seq-1}" if seq > 1 else None,
            "curator_annotation": "SECRET_CURATOR_LABEL", "change_summary": "SECRET_CURATOR_SUMMARY",
            **extra}


class WitnessImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.output = self.root / "output"
        network = patch.object(fetcher.urllib.request, "urlopen",
                               side_effect=AssertionError("Fixture tests must not access the network"))
        network.start()
        self.addCleanup(network.stop)

    def prepare(self, revisions, events=None, pages=None):
        pages = pages if pages is not None else [{"page_id": key, "page_family": "SECRET_FAMILY"}
                                                 for key in sorted({row["page_id"] for row in revisions})]
        events = events if events is not None else [
            {"event_id": "save:" + row["rev_id"], "event_type": "save", "revision_ref": row["rev_id"],
             "wiki": row["wiki"], "page": row["name"], "time": row["time"], "relation_type": "SECRET_RELATION"}
            for row in revisions]
        labels = [{"label": "unverified author label", "is_human_handle": False}]
        manifest = {"counts": {"revisions": {"value": len(revisions)}, "pages": {"value": len(pages)},
                               "labels": {"value": len(labels)}}, "population_counts": {}}
        for row in events:
            manifest["population_counts"].setdefault(row["event_type"], {"value": 0})["value"] += 1
        objects = {"revisions": revisions, "events": events, "pages": pages, "labels": labels}
        hashes = {}
        for key, value in objects.items():
            raw = b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode() for row in value)
            name = key + ".jsonl.gz"
            (self.source / name).write_bytes(gzip.compress(raw, mtime=0))
            hashes[name] = hashlib.sha256(raw).hexdigest()
        raw = json.dumps(manifest).encode()
        (self.source / "manifest.json.gz").write_bytes(gzip.compress(raw, mtime=0))
        hashes["manifest.json.gz"] = hashlib.sha256(raw).hexdigest()
        replacements = patch.dict(importer.WIKI_HASHES, hashes, clear=True)
        replacements.start()
        self.addCleanup(replacements.stop)
        spec = {**public.SOURCES["wiki"], "sha256": hashes["revisions.jsonl.gz"], "records": len(revisions)}
        source_spec = patch.dict(public.SOURCES, {"wiki": spec})
        source_spec.start()
        self.addCleanup(source_spec.stop)

    def read(self, path):
        return [json.loads(line) for line in (self.output / path).read_text().splitlines()]

    def run_import(self):
        return importer.import_archive(self.source, self.output)

    def assert_not_published(self):
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob(".wiki-import-*")), [])

    def test_deltas_preserve_offsets_restore_and_removed_evidence(self):
        rows = [revision(1, "alpha\nbeta\n"), revision(2, "alpha\nchanged\nbeta\n"),
                revision(3, "alpha\n"), revision(4, "alpha\nbeta\n"), revision(5, "alpha\nbeta\n")]
        self.prepare(rows)
        result = self.run_import()
        self.assertEqual(result["counts"]["restored_previous_body"], 1)
        self.assertEqual(result["counts"]["unchanged"], 1)
        self.assertEqual(result["counts"]["deletion_only_hunks"], 1)
        events = {row["event_id"]: row for row in self.read("delta/logs.jsonl")}
        source = {row["rev_id"]: row for row in rows}
        for mapping in self.read("delta/provenance.jsonl"):
            original = source[mapping["source_record_id"]]["body"]
            text = events[mapping["event_id"]]["text"]
            self.assertEqual(text, original[mapping["source_start"]:mapping["source_end"]])
        changes = self.read("delta/changes.jsonl")
        self.assertEqual(len(changes), len(rows))
        self.assertEqual(changes[3]["restores_revision_id"], rows[0]["rev_id"])
        self.assertEqual(changes[4]["edits"], [])
        for row, change in zip(rows, changes):
            before = source[change["prior_revision_id"]]["body"] if change["prior_revision_id"] else ""
            rebuilt = before
            for edit in reversed(change["edits"]):
                rebuilt = (rebuilt[:edit["before_start"]] + row["body"][edit["source_start"]:edit["source_end"]]
                           + rebuilt[edit["before_end"]:])
            self.assertEqual(rebuilt, row["body"])

    def test_first_available_snapshot_is_not_claimed_new_content(self):
        self.prepare([revision(9, "existing text\n", diff_base=None)])
        result = self.run_import()
        self.assertEqual(result["counts"]["first_available_snapshot"], 1)
        provenance = self.read("delta/provenance.jsonl")[0]
        self.assertTrue(provenance["earlier_revisions_unavailable"])
        self.assertEqual(provenance["transition"], "first_available_snapshot")

    def test_preserves_byte_mapping_without_transcoding_and_empty_snapshots(self):
        text = "café 😀\n".encode("utf-8").decode("latin1")
        rows = [revision(1, ""), revision(2, text, body_encoding="utf8"), revision(3, "")]
        self.prepare(rows)
        self.run_import()
        bodies = [row["text"] for row in self.read("logs.jsonl") if row["role"] == "wiki_revision"]
        self.assertEqual(bodies, ["", text, ""])
        self.assertEqual(self.read("delta/logs.jsonl")[0]["text"], text)

    def test_curator_labels_excluded_and_actor_identity_remains_unknown(self):
        self.prepare([revision(1, "author literally wrote SECRET_CURATOR_LABEL")])
        self.run_import()
        bodies = self.read("logs.jsonl")
        self.assertTrue(all(row["agent_id"] == "unknown" for row in bodies))
        self.assertEqual(bodies[1]["text"], "author literally wrote SECRET_CURATOR_LABEL")
        for path in ("logs.jsonl", "operations.jsonl", "delta/logs.jsonl"):
            rendered = (self.output / path).read_text()
            self.assertNotIn("SECRET_CURATOR_SUMMARY", rendered)
            self.assertNotIn("SECRET_RELATION", rendered)
            self.assertNotIn("SECRET_FAMILY", rendered)

    def test_checksum_failure_rejects_complete_import(self):
        self.prepare([revision(1, "text")])
        (self.source / "events.jsonl.gz").write_bytes(gzip.compress(b"{}\n"))
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.run_import()
        self.assert_not_published()

    def test_duplicate_revision_ids_rejected(self):
        self.prepare([revision(1, "one"), revision(1, "two")])
        with self.assertRaisesRegex(ValueError, "Duplicate rev_id"):
            self.run_import()
        self.assert_not_published()

    def test_duplicate_operation_ids_rejected(self):
        event = {"event_id": "duplicate", "event_type": "delete"}
        self.prepare([revision(1, "one")], events=[event, event])
        with self.assertRaisesRegex(ValueError, "Duplicate event_id"):
            self.run_import()
        self.assert_not_published()

    def test_missing_save_mapping_rejected(self):
        self.prepare([revision(1, "one")], events=[])
        with self.assertRaisesRegex(ValueError, "one-to-one"):
            self.run_import()
        self.assert_not_published()

    def test_manifest_declared_event_population_cannot_be_omitted(self):
        self.prepare([revision(1, "one")])
        path = self.source / "manifest.json.gz"
        manifest = json.loads(gzip.decompress(path.read_bytes()))
        manifest["population_counts"]["delete"] = {"kind": "event_population", "value": 1}
        # Relation counts are not physical event rows and must not be compared.
        manifest["population_counts"]["recreation"] = {"kind": "relation_count", "value": 7}
        raw = json.dumps(manifest).encode()
        path.write_bytes(gzip.compress(raw, mtime=0))
        importer.WIKI_HASHES["manifest.json.gz"] = hashlib.sha256(raw).hexdigest()
        with self.assertRaisesRegex(ValueError, "Publisher delete event count mismatch"):
            self.run_import()
        self.assert_not_published()

    def test_manifest_relation_count_does_not_require_event_rows(self):
        self.prepare([revision(1, "one")])
        path = self.source / "manifest.json.gz"
        manifest = json.loads(gzip.decompress(path.read_bytes()))
        manifest["population_counts"]["recreation"] = {"kind": "relation_count", "value": 7}
        manifest["population_counts"]["note"] = "Overlapping populations must not be summed."
        raw = json.dumps(manifest).encode()
        path.write_bytes(gzip.compress(raw, mtime=0))
        importer.WIKI_HASHES["manifest.json.gz"] = hashlib.sha256(raw).hexdigest()
        self.assertEqual(self.run_import()["counts"]["revisions"], 1)

    def test_invalid_body_hash_rejected_after_container_hash_validation(self):
        self.prepare([revision(1, "text", body_sha256="0" * 64)])
        with self.assertRaisesRegex(ValueError, "body hash"):
            self.run_import()
        self.assert_not_published()

    def test_diff_base_or_sequence_gap_rejected(self):
        self.prepare([revision(1, "first"), revision(3, "second", diff_base="wiki/page@1")])
        with self.assertRaisesRegex(ValueError, "revision gap"):
            self.run_import()
        self.assert_not_published()

    def test_malformed_input_rejected(self):
        with self.assertRaisesRegex(ValueError, "expected object"):
            list(importer.records(b"[]\n", "id"))
        with self.assertRaises(json.JSONDecodeError):
            list(importer.records(b"{broken\n", "id"))

    def test_final_newline_is_preserved_as_an_actual_edit(self):
        edits = importer.delta_spans("line", "line\n")
        self.assertEqual(edits, [{"op": "replace", "before_start": 0, "before_end": 4,
                                  "source_start": 0, "source_end": 5}])

    def test_unsafe_repository_paths_rejected(self):
        for value in ("../secret", "/absolute", "foo/../../secret"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                fetcher.safe_relative(value)

    def acquisition_fixture(self, cached_body=b"pinned evidence"):
        self.prepare([revision(1, "text")])
        cache = self.root / "cache"
        shutil.copytree(self.source, cache / "wiki")
        (cache / "witness").mkdir()
        (cache / "witness" / "README.md").write_bytes(cached_body)
        body = b"pinned evidence"
        tree = [{"type": "file", "path": "README.md", "size": len(body),
                 "oid": hashlib.sha1(b"blob " + str(len(body)).encode() + b"\0" + body).hexdigest()}]
        def fetch(url):
            if "/api/datasets/" in url:
                return json.dumps(tree).encode(), None
            if url == fetcher.WIKI_BASE.rstrip("/"):
                return b"public download index", None
            raise AssertionError("Unexpected fetch: " + url)
        return cache, fetch

    def test_acquisition_validates_cached_blobs_and_records_pinned_sources(self):
        cache, fetch = self.acquisition_fixture()
        with patch.object(fetcher, "fetch", side_effect=fetch):
            manifest = fetcher.acquire(self.output, cache)
        self.assertEqual(manifest["witness"]["revision"], fetcher.WITNESS_REVISION)
        self.assertEqual(len(manifest["wiki"]["files"]), 5)
        self.assertEqual((self.output / "witness/README.md").read_bytes(), b"pinned evidence")
        self.assertEqual(len(manifest["witness"]["files"]), 1)
        for item in manifest["wiki"]["files"]:
            data = gzip.decompress((self.output / "wiki" / item["path"]).read_bytes())
            self.assertEqual(hashlib.sha256(data).hexdigest(), item["expanded_sha256"])

    def test_acquisition_rejects_same_length_corrupt_cached_blob(self):
        cache, fetch = self.acquisition_fixture(b"edited evidence")
        with patch.object(fetcher, "fetch", side_effect=fetch):
            with self.assertRaisesRegex(ValueError, "Git blob mismatch"):
                fetcher.acquire(self.output, cache)
        self.assert_not_published()
        self.assertEqual(list(self.root.glob(".witness-acquire-*")), [])


if __name__ == "__main__":
    unittest.main()
