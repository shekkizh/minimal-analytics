#!/usr/bin/env python3
"""Audit a local Alignment Hub snapshot without inference or network requests.

Counts describe the archive's annotations, not independently verified behavior.
Source locator checks establish structure and references only, not entailment.
"""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


STATUSES = {"known", "not_reported", "not_yet_reviewed", "explicitly_unknown", "withheld", "not_applicable"}
BASES = {"source_reported", "source_interpretation", "curator_inference"}
GENERIC_LOCATORS = {"report reviewed", "report reviewed; value not established"}


def counts(values):
    return dict(sorted(Counter(values).items()))


def duplicate_summary(values):
    frequencies = Counter(values)
    groups = [n for n in frequencies.values() if n > 1]
    return {"groups": len(groups), "rows_in_groups": sum(groups),
            "extra_rows": sum(n - 1 for n in groups)}


def read_jsonl(path):
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError(f"{path.name}:{number}: expected an object")
        rows.append(row)
    return rows


def require_objects(rows, key, name):
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key]:
            raise ValueError(f"{name}: every record needs a nonempty {key}")


def evidence_lists(node):
    """Visit nested evidence arrays, including facts, labels and measurements."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "evidence":
                yield value
            else:
                yield from evidence_lists(value)
    elif isinstance(node, list):
        for value in node:
            yield from evidence_lists(value)


def component_sizes(nodes, edges):
    neighbors = {node: set() for node in nodes}
    for a, b in edges:
        if a in neighbors and b in neighbors:
            neighbors[a].add(b)
            neighbors[b].add(a)
    unseen, sizes = set(nodes), []
    while unseen:
        stack, size = [unseen.pop()], 0
        while stack:
            node = stack.pop()
            size += 1
            next_nodes = neighbors[node] & unseen
            unseen.difference_update(next_nodes)
            stack.extend(next_nodes)
        sizes.append(size)
    return sorted(sizes, reverse=True)


def parent_cycle_count(parents):
    """Count cycles in the single-parent directed graph, including self cycles."""
    done, cycles = set(), 0
    for start in sorted(parents):
        path, node = set(), start
        while node in parents and node not in done:
            if node in path:
                cycles += 1
                break
            path.add(node)
            node = parents[node]
        done.update(path)
    return cycles


def audit(root, revision=None):
    root = Path(root)
    paths = ["evidence/incidents.jsonl", "evidence/sources.json"]
    records = read_jsonl(root / paths[0])
    sources = json.loads((root / paths[1]).read_text(encoding="utf-8"))
    if not isinstance(sources, list):
        raise ValueError("sources.json must be an array")
    require_objects(records, "incident_id", "incidents")
    require_objects(sources, "source_id", "sources")
    ids = {r["incident_id"] for r in records}
    source_ids = {s["source_id"] for s in sources}
    issues = Counter({key: 0 for key in (
        "dangling_primary_source_references", "dangling_evidence_source_references",
        "malformed_evidence_arrays", "malformed_evidence_references",
        "empty_or_nonstring_locators", "generic_review_locators",
        "missing_required_fact_fields",
    )})
    ref_count = 0
    referenced = set()
    cited_records = Counter()
    for record in records:
        primary = record.get("primary_source_id")
        if primary not in source_ids:
            issues["dangling_primary_source_references"] += 1
        else:
            referenced.add(primary)
        record_sources = {primary} if primary in source_ids else set()
        for evidence in evidence_lists(record):
            if not isinstance(evidence, list):
                issues["malformed_evidence_arrays"] += 1
                continue
            for ref in evidence:
                ref_count += 1
                if not isinstance(ref, dict):
                    issues["malformed_evidence_references"] += 1
                    continue
                source_id = ref.get("source_id")
                if not isinstance(source_id, str) or source_id not in source_ids:
                    issues["dangling_evidence_source_references"] += 1
                else:
                    referenced.add(source_id)
                    record_sources.add(source_id)
                locator = ref.get("locator")
                if not isinstance(locator, str) or not locator.strip():
                    issues["empty_or_nonstring_locators"] += 1
                elif locator.strip().rstrip(".").lower() in GENERIC_LOCATORS:
                    issues["generic_review_locators"] += 1
        cited_records.update(record_sources)

    for record in records:
        if not isinstance(record.get("facts"), dict):
            raise ValueError("every incident needs a facts object")
    fields = {key for r in records for key in r["facts"]}
    schema_path = root / "evidence/incident.schema.json"
    if schema_path.exists():
        paths.append("evidence/incident.schema.json")
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        required_fields = set(schema.get("properties", {}).get("facts", {}).get("required", []))
        fields.update(required_fields)
        issues["missing_required_fact_fields"] = sum(len(required_fields - r["facts"].keys()) for r in records)
    fields = sorted(fields)
    field_coverage = {}
    all_statuses, all_bases = [], []
    for key in fields:
        facts = [r.get("facts", {}).get(key) for r in records]
        present = [f for f in facts if isinstance(f, dict)]
        known = [f for f in present if f.get("status") == "known"]
        statuses = [f.get("status") or "missing" for f in present]
        bases = [f.get("basis") or "unspecified" for f in present]
        all_statuses.extend(statuses)
        all_bases.extend(bases)
        field_coverage[key] = {
            "present": len(present), "missing_or_malformed": len(records) - len(present),
            "status": counts(statuses), "basis": counts(bases),
            "known_with_evidence": sum(isinstance(f.get("evidence"), list) and bool(f["evidence"]) for f in known),
        }
        issues["unexpected_fact_status"] += sum(s not in STATUSES for s in statuses)
        issues["unexpected_fact_basis"] += sum(b not in BASES | {"unspecified"} for b in bases)
        issues["known_facts_without_evidence"] += sum(not isinstance(f.get("evidence"), list) or not f["evidence"] for f in known)
        issues["known_facts_with_null_value"] += sum(f.get("value") is None for f in known)
        issues["nonknown_facts_with_value"] += sum(f.get("status") != "known" and f.get("value") is not None for f in present)
        issues["known_facts_without_basis"] += sum(not f.get("basis") for f in known)

    parents = {r["incident_id"]: r["parent_incident_id"] for r in records if r.get("parent_incident_id")}
    related = [(r["incident_id"], rel.get("incident_id"), rel.get("relationship", "unspecified"))
               for r in records for rel in r.get("related_incidents", [])]
    issues["dangling_parent_references"] = sum(p not in ids for p in parents.values())
    issues["dangling_related_references"] = sum(b not in ids for _, b, _ in related)
    issues["self_related_references"] = sum(a == b for a, b, _ in related)
    issues["parent_cycles"] = parent_cycle_count(parents)
    edges = set(parents.items()) | {(a, b) for a, b, _ in related}
    normalized_titles = [" ".join(r.get("title", "").casefold().split()) for r in records]

    measurements = [m for r in records for m in r.get("measurements", [])]
    numeric = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    positive_denominator = lambda m: numeric(m.get("denominator")) and m["denominator"] > 0
    safeguard_rows = [(r["incident_id"], item) for r in records
                      for item in (r.get("facts", {}).get("safeguards", {}).get("value") or [])
                      if isinstance(item, dict)]
    safeguards_by_type = defaultdict(set)
    for incident_id, item in safeguard_rows:
        safeguards_by_type[item.get("safeguard", "unspecified")].add(incident_id)

    flat = None
    if (root / "data/incidents.jsonl").exists():
        paths.append("data/incidents.jsonl")
        flat = read_jsonl(root / paths[-1])
        require_objects(flat, "id", "flat incidents")
        flat_ids = {r["id"] for r in flat}
        issues["structured_ids_missing_from_flat"] = len(ids - flat_ids)
        issues["flat_ids_missing_from_structured"] = len(flat_ids - ids)
        issues["duplicate_flat_id_extra_rows"] = duplicate_summary(r["id"] for r in flat)["extra_rows"]
    hashes = {}
    for relative in paths:
        data = (root / relative).read_bytes()
        hashes[relative] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    url_counts = duplicate_summary(s.get("url") for s in sources if s.get("url"))
    review = [r.get("review", {}) for r in records]
    return {
        "audit_version": 1,
        "dataset": {"repository": "witness-archive/alignment-hub", "revision": revision,
                    "revision_basis": "caller_supplied; compare file hashes with acquisition manifest" if revision else "not_supplied",
                    "input_files": hashes},
        "scope": "Full local snapshot; deterministic metadata and structural checks only; no source entailment or semantic truth assessment.",
        "records": {"total": len(records), "unique_ids": len(ids),
                    "schema_versions": counts(r.get("schema_version", "unspecified") for r in records),
                    "record_units": counts(r.get("record_unit", "unspecified") for r in records),
                    "evidence_contexts": counts(r.get("evidence_context", "unspecified") for r in records),
                    "context_basis": counts(r.get("context_basis", "unspecified") for r in records),
                    "tagging_basis": counts(r.get("tagging_basis", "unspecified") for r in records),
                    "flat_rows": len(flat) if flat is not None else None,
                    "flat_strength": counts(r.get("strength", "unspecified") for r in flat) if flat is not None else None},
        "review": {"states": counts(r.get("state", "unspecified") for r in review),
                   "human_reviewed": sum(r.get("human_reviewed") is True for r in review),
                   "independently_reproduced": sum(r.get("independently_reproduced") is True for r in review),
                   "human_reviewed_field_missing": sum("human_reviewed" not in r for r in review),
                   "independently_reproduced_field_missing": sum("independently_reproduced" not in r for r in review)},
        "facts": {"total": len(all_statuses), "status": counts(all_statuses), "basis": counts(all_bases), "fields": field_coverage},
        "sources": {"total": len(sources), "unique_ids": len(source_ids), "referenced": len(referenced),
                    "unreferenced": len(source_ids - referenced),
                    "version_status": counts(s.get("version_status", "unspecified") for s in sources),
                    "source_type": counts(s.get("source_type", "unspecified") for s in sources),
                    "with_content_hash": sum(bool(s.get("content_hash")) for s in sources),
                    "with_sha256_format_hash": sum(bool(re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", s.get("content_hash") or "")) for s in sources),
                    "with_archive_reference": sum(bool(s.get("archived_snapshot")) for s in sources),
                    "hash_scope": counts(s.get("hash_scope") or "unspecified" for s in sources),
                    "with_http_url": sum(urlsplit(s.get("url") or "").scheme in {"http", "https"} and bool(urlsplit(s.get("url") or "").netloc) for s in sources),
                    "duplicate_url_groups": url_counts,
                    "records_per_cited_source_histogram": counts(str(n) for n in cited_records.values()),
                    "evidence_reference_occurrences": ref_count},
        "relationships": {"parent_edges": len(parents), "records_without_parent": sum(not r.get("parent_incident_id") for r in records),
                          "related_edges": len(related), "relationship_types": counts(kind for _, _, kind in related),
                          "connected_component_sizes": component_sizes(ids, edges),
                          "duplicate_incident_ids": duplicate_summary(r["incident_id"] for r in records),
                          "duplicate_source_ids": duplicate_summary(s["source_id"] for s in sources),
                          "exact_duplicate_rows": duplicate_summary(json.dumps(r, sort_keys=True) for r in records),
                          "normalized_duplicate_titles": duplicate_summary(t for t in normalized_titles if t),
                          "note": "Components use declared parent/related edges only; absence of edges or duplicate titles does not establish independent incidents."},
        "coverage": {"behavior_tags": counts(tag for r in records for tag in set(r.get("behavior_tags", []))),
                     "labels": counts(label for r in records for label in {x["name"] for x in r.get("labels", [])}),
                     "categories": counts(c for r in records for c in set(r.get("categories", []))),
                     "records_without_labels": sum(not r.get("labels") for r in records),
                     "safeguard_records": len({i for i, _ in safeguard_rows}), "safeguard_items": len(safeguard_rows),
                     "safeguard_record_counts": {k: len(v) for k, v in sorted(safeguards_by_type.items())},
                     "safeguard_states": counts(x.get("state", "unspecified") for _, x in safeguard_rows),
                     "safeguard_basis": counts(x.get("basis", "unspecified") for _, x in safeguard_rows)},
        "measurements": {"total": len(measurements), "records_with_measurements": sum(bool(r.get("measurements")) for r in records),
                         "units": counts(m.get("unit", "unspecified") for m in measurements),
                         "basis": counts(m.get("basis", "unspecified") for m in measurements),
                         "missing_denominator": sum(m.get("denominator") is None for m in measurements),
                         "positive_numeric_denominator": sum(positive_denominator(m) for m in measurements),
                         "nonpositive_or_nonnumeric_denominator": sum(m.get("denominator") is not None and not positive_denominator(m) for m in measurements),
                         "count_without_denominator": sum(m.get("count") is not None and m.get("denominator") is None for m in measurements),
                         "rate_without_denominator": sum(m.get("rate_percent") is not None and m.get("denominator") is None for m in measurements),
                         "records_without_positive_measurement_denominator": sum(not any(positive_denominator(m) for m in r.get("measurements", [])) for r in records),
                         "note": "Missing means absent/null in structured measurements; prose may supply other context. Units and populations differ; these denominators do not support an archive-wide incident rate."},
        "structural_checks": dict(sorted(issues.items())),
        "limitations": [
            "Known and source_reported are upstream annotations, not this audit's validation.",
            "Locators are checked for presence and referenced source existence only; no quote matching, URL fetching or entailment checks occur.",
            "A recorded content hash does not preserve source bytes or prove an archive exists; archive references are not fetched.",
            "Labels overlap and related entries may describe the same event; totals are not independent incidents or prevalence estimates.",
            "No raw incident prose, source URLs, or per-record identifiers are included in this aggregate report.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Snapshot root containing evidence/ and optionally data/")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--revision", help="Pinned dataset revision supplied by acquisition; input hashes are always recorded")
    args = parser.parse_args()
    if args.revision and not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("--revision must be a full lowercase 40-character Git revision")
    report = audit(args.input, args.revision)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"records": report["records"]["total"], "sources": report["sources"]["total"], "output": str(args.output)}))


if __name__ == "__main__":
    main()
