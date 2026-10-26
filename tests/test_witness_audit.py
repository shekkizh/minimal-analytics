import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "audit_witness.py"
spec = importlib.util.spec_from_file_location("audit_witness", SCRIPT)
witness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(witness)


def fact(value=None, status="not_reported", evidence=None):
    return {"value": value, "status": status,
            "basis": "source_reported" if status == "known" else None,
            "evidence": evidence if evidence is not None else [{"source_id": "S01", "locator": "Section 2"}]}


def record(identifier="case-a"):
    return {"incident_id": identifier, "title": "A reported behavior", "primary_source_id": "S01",
            "facts": {"summary": fact("Private source prose must not enter aggregates", "known"),
                      "frequency_description": fact()},
            "review": {"state": "ai_source_checked", "human_reviewed": False, "independently_reproduced": False},
            "parent_incident_id": None, "related_incidents": [], "measurements": [],
            "labels": [{"name": "Fabrication", "evidence": [{"source_id": "S01", "locator": "Section 2"}]}],
            "behavior_tags": ["fabrication"], "categories": ["misbehavior"]}


class WitnessAuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "evidence").mkdir()
        self.sources = [{"source_id": "S01", "url": "https://example.org/private-source",
                         "content_hash": "sha256:" + "1" * 64,
                         "archived_snapshot": None, "version_status": "live_page_unpinned"}]

    def write(self, records, sources=None, flat=None):
        (self.root / "evidence/incidents.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
        (self.root / "evidence/sources.json").write_text(json.dumps(self.sources if sources is None else sources))
        if flat is not None:
            (self.root / "data").mkdir(exist_ok=True)
            (self.root / "data/incidents.jsonl").write_text("".join(json.dumps(r) + "\n" for r in flat))

    def test_deterministic_aggregate_does_not_leak_record_prose_or_identifiers(self):
        self.write([record()])
        result = witness.audit(self.root, "a" * 40)
        self.assertEqual(result, witness.audit(self.root, "a" * 40))
        self.assertEqual(result["dataset"]["revision"], "a" * 40)
        self.assertEqual(result["facts"]["status"], {"known": 1, "not_reported": 1})
        self.assertEqual(result["review"]["human_reviewed"], 0)
        self.assertEqual(result["sources"]["with_archive_reference"], 0)
        output = json.dumps(result)
        for secret in ["case-a", "Private source prose", "private-source", "Section 2"]:
            self.assertNotIn(secret, output)
        self.assertEqual(result["structural_checks"]["dangling_evidence_source_references"], 0)

    def test_all_nested_references_are_checked_but_present_locator_is_not_entailment(self):
        row = record()
        row["primary_source_id"] = "missing"
        row["models"] = [{"checkpoint": {"evidence": [{"source_id": "missing", "locator": ""}]}}]
        row["labels"][0]["evidence"] = [{"source_id": "S01", "locator": "Report reviewed."}]
        row["facts"]["summary"]["evidence"] = ["malformed", {"source_id": "S01", "locator": 7}]
        row["other"] = {"evidence": "not-an-array"}
        self.write([row])
        checks = witness.audit(self.root)["structural_checks"]
        self.assertEqual(checks["dangling_primary_source_references"], 1)
        self.assertEqual(checks["dangling_evidence_source_references"], 1)
        self.assertEqual(checks["empty_or_nonstring_locators"], 2)
        self.assertEqual(checks["generic_review_locators"], 1)
        self.assertEqual(checks["malformed_evidence_references"], 1)
        self.assertEqual(checks["malformed_evidence_arrays"], 1)

    def test_duplicates_parent_cycles_and_dangling_edges_are_reported(self):
        a, b, c = record("a"), record("b"), record("c")
        a["parent_incident_id"], b["parent_incident_id"] = "b", "a"
        a["related_incidents"] = [{"incident_id": "missing", "relationship": "same_report"}]
        c["related_incidents"] = [{"incident_id": "c", "relationship": "same_report"}]
        self.write([a, b, c, copy.deepcopy(c)], self.sources + copy.deepcopy(self.sources),
                   flat=[{"id": "a"}, {"id": "a"}, {"id": "other"}])
        result = witness.audit(self.root)
        self.assertEqual(result["relationships"]["duplicate_incident_ids"]["extra_rows"], 1)
        self.assertEqual(result["relationships"]["duplicate_source_ids"]["extra_rows"], 1)
        self.assertEqual(result["relationships"]["exact_duplicate_rows"]["extra_rows"], 1)
        self.assertEqual(result["relationships"]["connected_component_sizes"], [2, 1])
        self.assertEqual(result["structural_checks"]["parent_cycles"], 1)
        self.assertEqual(result["structural_checks"]["dangling_related_references"], 1)
        self.assertEqual(result["structural_checks"]["duplicate_flat_id_extra_rows"], 1)
        self.assertEqual(result["structural_checks"]["structured_ids_missing_from_flat"], 2)
        self.assertEqual(result["structural_checks"]["flat_ids_missing_from_structured"], 1)

    def test_rates_and_zero_counts_do_not_create_denominators(self):
        row = record()
        row["measurements"] = [{"count": 0, "denominator": None, "rate_percent": 0},
                               {"count": 3, "denominator": 10, "rate_percent": 30},
                               {"denominator": 0}, {"denominator": True}]
        self.write([row, record("b")])
        metrics = witness.audit(self.root)["measurements"]
        self.assertEqual(metrics["missing_denominator"], 1)
        self.assertEqual(metrics["count_without_denominator"], 1)
        self.assertEqual(metrics["rate_without_denominator"], 1)
        self.assertEqual(metrics["positive_numeric_denominator"], 1)
        self.assertEqual(metrics["nonpositive_or_nonnumeric_denominator"], 2)
        self.assertEqual(metrics["records_without_positive_measurement_denominator"], 1)

    def test_unknown_status_is_not_false_and_required_absent_field_is_counted(self):
        row = record()
        row["facts"].update({"known_false": fact(False, "known"), "known_zero": fact(0, "known"),
                             "withheld": fact(None, "withheld"), "inapplicable": fact(None, "not_applicable"),
                             "broken": fact(None, "known", [])})
        self.write([row])
        schema = {"properties": {"facts": {"required": ["summary", "absent_everywhere"]}}}
        (self.root / "evidence/incident.schema.json").write_text(json.dumps(schema))
        result = witness.audit(self.root)
        self.assertEqual(result["structural_checks"]["unexpected_fact_status"], 0)
        self.assertEqual(result["structural_checks"]["known_facts_with_null_value"], 1)
        self.assertEqual(result["structural_checks"]["known_facts_without_evidence"], 1)
        self.assertEqual(result["structural_checks"]["missing_required_fact_fields"], 1)
        self.assertEqual(result["facts"]["fields"]["absent_everywhere"]["missing_or_malformed"], 1)

    def test_hashes_archives_and_safeguards_are_distinct(self):
        row = record()
        row["facts"]["safeguards"] = fact([
            {"safeguard": "network_isolation", "state": "bypassed", "basis": "source_reported"},
            {"safeguard": "network_isolation", "state": "in_place", "basis": "source_interpretation"},
        ], "known")
        bare_hash_source = {**self.sources[0], "source_id": "S02", "content_hash": "2" * 64,
                            "archived_snapshot": "https://example.org/archive"}
        self.write([row], self.sources + [bare_hash_source])
        result = witness.audit(self.root)
        self.assertEqual(result["sources"]["with_sha256_format_hash"], 2)
        self.assertEqual(result["sources"]["with_archive_reference"], 1)
        self.assertEqual(result["sources"]["unreferenced"], 1)
        self.assertEqual(result["coverage"]["safeguard_items"], 2)
        self.assertEqual(result["coverage"]["safeguard_record_counts"]["network_isolation"], 1)

    def test_cli_records_input_hashes_and_rejects_abbreviated_revision(self):
        self.write([record()])
        destination = self.root / "output/report.json"
        command = [sys.executable, str(SCRIPT), "--input", str(self.root), "--output", str(destination)]
        result = subprocess.run(command + ["--revision", "a" * 40], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(destination.read_text())
        self.assertEqual(len(data["dataset"]["input_files"]["evidence/incidents.jsonl"]["sha256"]), 64)
        bad = subprocess.run(command + ["--revision", "abc"], capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_malformed_rows_fail_instead_of_silently_dropping_them(self):
        self.write([record()])
        (self.root / "evidence/incidents.jsonl").write_text('[]\n')
        with self.assertRaisesRegex(ValueError, "expected an object"):
            witness.audit(self.root)
        self.write([{**record(), "incident_id": None}])
        with self.assertRaisesRegex(ValueError, "nonempty incident_id"):
            witness.audit(self.root)


if __name__ == "__main__":
    unittest.main()
