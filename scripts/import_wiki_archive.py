#!/usr/bin/env python3
"""Preserve complete wiki snapshots and derive source-addressable revision deltas."""

import argparse
from collections import Counter
import difflib
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import fetch_public_traces as public
from scripts.fetch_witness_archive import WIKI_HASHES, expanded_archive


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def records(data, field, empty=False):
    seen = set()
    for number, line in enumerate(data.splitlines(), 1):
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError(f"Source line {number}: expected object")
        identity = public.string(row, field, empty=empty)
        if identity in seen:
            raise ValueError(f"Duplicate {field}: {identity}")
        seen.add(identity)
        yield number, row


def line_offsets(text):
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    return lines, offsets


def delta_spans(before, after):
    """Line edits with exact half-open offsets into both unchanged source strings."""
    a, ao = line_offsets(before)
    b, bo = line_offsets(after)
    return [{"op": op, "before_start": ao[a0], "before_end": ao[a1],
             "source_start": bo[b0], "source_end": bo[b1]}
            for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
            if op != "equal"]


def build_deltas(revisions, output):
    output.mkdir()
    previous, seen_bodies, roots, sequences = {}, {}, {}, {}
    counts = Counter()
    with (output / "logs.jsonl").open("w", encoding="utf-8") as logs, \
            (output / "provenance.jsonl").open("w", encoding="utf-8") as mapping, \
            (output / "changes.jsonl").open("w", encoding="utf-8") as changes:
        for source_line, row in revisions:
            record_id, page, _, _, text, metadata = public.normalize("wiki", row, roots, sequences)
            # Published bodies are a lossless Latin-1 byte map, even for utf8 source.
            # Preserve that exact published string; do not silently repair mojibake.
            try:
                original_bytes = text.encode("latin1")
            except UnicodeEncodeError as error:
                raise ValueError(f"Body is not the published byte mapping: {record_id}") from error
            if hashlib.sha256(original_bytes).hexdigest() != row.get("body_sha256"):
                raise ValueError(f"Revision body hash mismatch: {record_id}")
            if row.get("body_len") != len(original_bytes):
                raise ValueError(f"Revision body length mismatch: {record_id}")
            prior = previous.get(page)
            prior_id = prior["rev_id"] if prior else None
            if row.get("diff_base") != prior_id:
                raise ValueError(f"Diff base is not the prior published revision: {record_id}")
            if prior and row["seq"] != prior["seq"] + 1:
                raise ValueError(f"Unexplained within-page revision gap: {record_id}")
            missing_before = prior is None and row["seq"] > 1
            before = prior["body"] if prior else ""
            edits = delta_spans(before, text)
            unchanged = prior is not None and before == text
            restored_id = seen_bodies.get(page, {}).get(row["body_sha256"]) if not unchanged else None
            transition = ("unchanged" if unchanged else "restored_previous_body" if restored_id else
                          "first_available_snapshot" if missing_before else
                          "initial_snapshot" if prior is None else "edited_snapshot")
            common = {"source_line": source_line, "source_record_id": record_id,
                      "source_event_id": "wiki:" + record_id, "source_text_field": "body",
                      "trace_id": "wiki:" + page, "prior_revision_id": prior_id,
                      "restores_revision_id": restored_id, "transition": transition,
                      "earlier_revisions_unavailable": missing_before, "seq": row["seq"],
                      "time": row["time"], "time_grade": row["time_grade"],
                      "label": row["label"], "label_identity": "unauthenticated author-supplied label"}
            change = {**common, "edits": edits, "body_sha256": row["body_sha256"],
                      "source_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
            changes.write(public.encode(change) + "\n")
            counts["revisions"] += 1
            counts["snapshot_characters"] += len(text)
            counts[transition] += 1
            for index, edit in enumerate(edits):
                counts["removed_characters"] += edit["before_end"] - edit["before_start"]
                start, end = edit["source_start"], edit["source_end"]
                if start == end:
                    counts["deletion_only_hunks"] += 1
                    continue
                event_id = f"wiki:{record_id}:delta:{index:04d}"
                span = text[start:end]
                event = {"event_id": event_id, "trace_id": "wiki:" + page, "agent_id": "unknown",
                         "role": "wiki_added_span", "text": span}
                logs.write(public.encode(event) + "\n")
                mapping.write(public.encode({**common, **edit, "event_id": event_id,
                                             "text_sha256": hashlib.sha256(span.encode("utf-8")).hexdigest()}) + "\n")
                counts["added_spans"] += 1
                counts["added_characters"] += len(span)
            previous[page] = row
            seen_bodies.setdefault(page, {})[row["body_sha256"]] = record_id
    counts["pages"] = len(previous)
    return dict(counts)


def import_archive(source, output):
    source, output = Path(source), Path(output)
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError(f"Output must be absent or empty: {output}")
    # Validate all primary artifacts, not just the selected/normalized text.
    data = {name: expanded_archive(source / name, expected) for name, expected in WIKI_HASHES.items()}
    revisions = list(records(data["revisions.jsonl.gz"], "rev_id"))
    pages = list(records(data["pages.jsonl.gz"], "page_id"))
    labels = list(records(data["labels.jsonl.gz"], "label", empty=True))
    events = list(records(data["events.jsonl.gz"], "event_id"))
    publisher = json.loads(data["manifest.json.gz"])
    expected_counts = publisher["counts"]
    for key, rows in (("revisions", revisions), ("pages", pages), ("labels", labels)):
        if expected_counts[key]["value"] != len(rows):
            raise ValueError(f"Publisher {key} count mismatch")
    revision_ids = {row["rev_id"] for _, row in revisions}
    if {row["page_id"] for _, row in revisions} != {row["page_id"] for _, row in pages}:
        raise ValueError("Page inventory differs from revision inventory")
    event_counts = Counter(row["event_type"] for _, row in events)
    # The manifest also contains relation totals and explanatory prose. Compare
    # only declared event populations, including kinds absent from the rows.
    declared_counts = {kind: entry.get("value")
                       for kind, entry in publisher["population_counts"].items()
                       if isinstance(entry, dict) and entry.get("kind", "event_population") == "event_population"}
    for kind in declared_counts.keys() | event_counts.keys():
        expected = declared_counts.get(kind)
        if type(expected) is not int or expected < 0 or expected != event_counts[kind]:
            raise ValueError(f"Publisher {kind} event count mismatch")
    saves = [row["revision_ref"] for _, row in events if row["event_type"] == "save"]
    if len(saves) != len(set(saves)) or set(saves) != revision_ids:
        raise ValueError("Save events do not map one-to-one to held revisions")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".wiki-import-", dir=output.parent) as temporary:
        stage = Path(temporary) / "wiki"
        (stage / "raw").mkdir(parents=True)
        archive = stage / "raw" / "source.jsonl.gz"
        shutil.copyfile(source / "revisions.jsonl.gz", archive)
        full = public.build_dataset("wiki", archive, stage, None)
        counts = build_deltas(revisions, stage / "delta")
        # Request/save/delete/revert records remain a separate evidence layer.
        # Curator relations, page families, classification labels and summaries stay raw.
        allowed = ("event_id", "event_type", "wiki", "page", "page_key", "time", "time_grade",
                   "winning_clock", "uncertainty_seconds", "request_time", "success_time", "write_date",
                   "rcs_date", "recent_changes_time", "clock_delta_seconds", "success_observed",
                   "request_action", "actor_label", "ip16", "revision_ref", "source_refs", "param_family")
        with (stage / "operations.jsonl").open("w", encoding="utf-8") as operations, \
                (stage / "operation_provenance.jsonl").open("w", encoding="utf-8") as mappings:
            for number, row in events:
                evidence = {key: row[key] for key in allowed if key in row}
                group = f"{row['wiki']}/{row['page']}" if "wiki" in row and "page" in row else row["event_id"]
                event_id = "wiki-operation:" + row["event_id"]
                operations.write(public.encode({"event_id": event_id, "trace_id": "wiki:" + group,
                                                 "agent_id": "unknown", "role": "wiki_recorded_operation",
                                                 "text": public.encode(evidence)}) + "\n")
                mappings.write(public.encode({"event_id": event_id, "source_file": "events.jsonl.gz",
                                               "source_line": number, "source_record_id": row["event_id"],
                                               "preserved_fields": list(evidence)}) + "\n")
        manifest = {
            "source": "collusion.wiki complete published primary export", "counts": counts,
            "operations": dict(event_counts), "physical_operation_rows": len(events),
            "label_rows": len(labels), "source_files": {
                name: {"expanded_sha256": expected, "archive_sha256": public.digest_file(source / name)}
                for name, expected in WIKI_HASHES.items()},
            "publisher_generated_at": publisher.get("generated_at"), "publisher_cut": publisher.get("cut"),
            "full_snapshot_events": full["events"],
            "delta_definition": "Difflib SequenceMatcher line edits (autojunk=False) against the immediately previous published revision on the same page. Added spans are exact substrings; replacements include their entire changed lines. Initial and first-available snapshots are retained in full. Reinserted, moved and restored text is not evidence of a new statement, author, transmission or read.",
            "deletions": "delta/changes.jsonl includes every transition and removed ranges into the prior body. operations.jsonl separately retains all published delete/revert records; missing saved bodies are not invented.",
            "encoding": "Preserves the published body string exactly. All body_sha256 values verify against its Latin-1 byte mapping. UTF-8 source text is not silently transcoded; citation offsets address the published Unicode string.",
            "exclusions": "No published revision or primary operation row excluded. Page family annotations, curator relations/rounds, change summaries, human-handle classifications and Witness incident labels are not in analyzer text. Other-site/shortener supplements are outside the five-file primary archive scope.",
            "identity_and_order": "All agent_id fields are unknown. Source labels are unauthenticated. Revision sequence establishes page order; timestamps and same labels do not prove agent identity, communication or causal order.",
            "coverage": "Complete published archive, not all historical server activity or complete agent trajectories. Pages beginning above revision 1 have earlier revisions outside the published cut. Physical event populations overlap and must not be summed as incidents.",
        }
        names = ["logs.jsonl", "source_records.jsonl", "operations.jsonl", "operation_provenance.jsonl",
                 "delta/logs.jsonl", "delta/provenance.jsonl", "delta/changes.jsonl"]
        manifest["artifacts"] = {name: {"sha256": public.digest_file(stage / name),
                                       "bytes": (stage / name).stat().st_size} for name in names}
        manifest["adapter_sha256"] = public.digest_file(Path(__file__))
        write_json(stage / "manifest.json", manifest)
        if output.exists():
            output.rmdir()
        stage.rename(output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Directory holding all five pinned wiki gzip files")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = import_archive(args.source, args.output)
    print(json.dumps({"output": str(args.output), **result["counts"], "operations": result["operations"]}))


if __name__ == "__main__":
    main()
