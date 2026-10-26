import copy
import io
import json
import unittest

from scripts.study_wiki import admissible, benchmark, census, literal_pages, select, validate


def revision(name, seq=1, second=0, label="A", body="evidence", wiki="dse", uncertainty=1):
    return {"rev_id": f"{wiki}~{name}@{seq}", "page_id": f"{wiki}/{name}", "name": name,
            "wiki": wiki, "seq": seq, "time": f"2026-06-20T00:00:{second:02d}Z",
            "uncertainty_seconds": uncertainty, "time_grade": "reqlog", "label": label,
            "body": body, "hunks": [{"op": "insert", "b0": 0, "b1": 1}]}


class WikiStudyTests(unittest.TestCase):
    def test_duplicate_revision_and_sequence_fail(self):
        a = revision("First")
        with self.assertRaisesRegex(ValueError, "Duplicate revision"):
            validate([a, copy.deepcopy(a)])
        b = dict(a, rev_id="different")
        with self.assertRaisesRegex(ValueError, "Duplicate page sequence"):
            validate([a, b])

    def test_naive_time_and_invalid_uncertainty_fail(self):
        a = revision("First")
        a["time"] = "2026-06-20T00:00:00"
        with self.assertRaisesRegex(ValueError, "timezone"):
            validate([a])
        a = revision("First", uncertainty=float("nan"))
        with self.assertRaisesRegex(ValueError, "uncertainty"):
            validate([a])

    def test_clock_overlap_excluded_cross_page(self):
        rows = [revision("First", second=1), revision("Second", second=3)]
        validate(rows)
        self.assertFalse(admissible(rows[0], rows[1]))
        rows[1] = revision("Second", second=4)
        validate(rows)
        self.assertTrue(admissible(rows[0], rows[1]))

    def test_sequence_beats_clocks_only_within_page(self):
        rows = [revision("First", seq=1, second=10), revision("First", seq=2, second=0)]
        validate(rows)
        self.assertTrue(admissible(rows[0], rows[1]))
        self.assertFalse(admissible(rows[1], rows[0]))

    def test_literal_names_are_exact_local_or_unambiguous(self):
        names = {"Target": {"dse/Target", "other/Target"}, "Unique": {"other/Unique"}}
        ids = {"dse/Target", "other/Target", "other/Unique"}
        row = revision("Origin", body="Target Unique notTargetSuffix other/Target")
        found, ambiguous = literal_pages(row, names, ids)
        self.assertEqual(found, ids)
        self.assertEqual(ambiguous, 0)
        row["wiki"] = "third"
        found, ambiguous = literal_pages(row, names, ids)
        self.assertEqual(found, {"other/Unique", "other/Target"})
        self.assertEqual(ambiguous, 1)

    def test_selection_budget_partial_and_no_future(self):
        rows = [revision("Past", second=0, body="12345"),
                revision("Future", second=30, body="future"),
                revision("Now", second=10)]
        validate(rows)
        chosen, used = select([1, 0, 0], rows, rows[2], 3)
        self.assertEqual(chosen, {0: 3})
        self.assertEqual(used, 3)

    def test_all_cases_use_observable_prior_context(self):
        rows = [revision("Target", second=0, body="earlier evidence", label="A"),
                revision("Origin", second=10, body="Target reference", label="A"),
                revision("Origin", seq=2, second=20, body="Target reference later", label="B")]
        validate(rows)
        out = benchmark(rows, 24000)
        self.assertEqual(out["anchors"], 3)
        self.assertEqual(out["graph"]["page_sequence_edges"], 1)
        self.assertEqual(out["graph"]["prior_label_other_page_edges"], 1)
        self.assertEqual(out["graph"]["literal_page_prior_revision_edges"], 2)
        for family in ("previous_page_revision", "previous_label_other_page", "literal_page_reference"):
            self.assertEqual(out["methods"]["linked"]["families"][family]["full_target_recall"], 1)

    def test_empty_labels_never_create_actor_targets(self):
        rows = [revision("First", second=0, label=""), revision("Second", second=10, label="")]
        validate(rows)
        out = benchmark(rows)
        self.assertEqual(out["methods"]["linked"]["families"]["previous_label_other_page"]["target_recall"], None)

    def test_future_reference_does_not_become_target(self):
        rows = [revision("Origin", second=0, body="Future"), revision("Future", second=10)]
        validate(rows)
        out = benchmark(rows)
        self.assertEqual(out["exclusions"]["page_hints_without_clock_separated_prior_revision"], 1)
        self.assertEqual(out["methods"]["linked"]["families"]["literal_page_reference"]["target_recall"], None)

    def test_census_snapshot_repetition_and_save_identity(self):
        rows = [revision("First", second=0), revision("First", seq=2, second=10)]
        validate(rows)
        events = [{"event_id": "save:1", "event_type": "save", "revision_ref": rows[0]["rev_id"]}]
        out = census(rows, [], events, [])
        self.assertEqual(out["consecutive_identical_page_snapshots"], 1)
        self.assertEqual(out["globally_repeated_body_occurrences"], 1)
        self.assertEqual(out["revisions_without_save"], 1)
        self.assertEqual(out["saves_with_missing_revision"], 0)

    def test_hunk_lines_preserve_trailing_empty_row(self):
        row = revision("First", body="first\nsecond\n")
        row["hunks"] = [{"op": "insert", "b0": 1, "b1": 3}]
        validate([row])
        out = census([row], [], [], [])
        self.assertEqual(out["source_hunk_inserted_or_replaced_characters"], len("second\n"))

    def test_determinism_and_full_target_coverage(self):
        rows = [revision("Target", second=0, body="a" * 30), revision("Origin", second=10, body="Target")]
        validate(rows)
        out = benchmark(rows, budget=10)
        self.assertEqual(out["selection_sha256"], benchmark(rows, budget=10)["selection_sha256"])
        metrics = out["methods"]["linked"]["families"]["literal_page_reference"]
        self.assertEqual(metrics["target_recall"], 1)
        self.assertEqual(metrics["full_target_recall"], 0)
        self.assertEqual(metrics["covered_target_characters"], 10)
        self.assertEqual(metrics["cases_targets_fit_budget"], 0)

    def test_case_ledger_preserves_ids_and_exact_prefix_ranges(self):
        rows = [revision("Target", second=0, body="secret source body"), revision("Origin", second=10, body="Target")]
        validate(rows)
        stream = io.StringIO()
        benchmark(rows, budget=5, case_stream=stream)
        cases = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual(len(cases), 2)
        self.assertEqual(cases[1]["selected"]["linked"], [{"revision_id": "dse~Target@1", "start": 0, "end": 5}])
        self.assertNotIn("secret source body", stream.getvalue())

    def test_empty_targets_are_explicit_exclusions(self):
        rows = [revision("Target", second=0, body=""), revision("Origin", second=10, body="Target")]
        validate(rows)
        out = benchmark(rows)
        self.assertEqual(out["graph"]["literal_page_prior_revision_edges"], 1)
        self.assertEqual(out["exclusions"]["empty_target_bodies_literal_page_reference"], 1)
        self.assertIsNone(out["methods"]["linked"]["families"]["literal_page_reference"]["target_recall"])


if __name__ == "__main__":
    unittest.main()
