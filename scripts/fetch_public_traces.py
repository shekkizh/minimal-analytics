#!/usr/bin/env python3
"""Fetch pinned, redacted public evidence; never execute it or visit its links."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import urllib.request


SOURCES = {
    "wiki": {
        "url": "https://collusion.wiki/explorer/download/revisions.jsonl.gz",
        "report": "https://collusion.wiki/",
        "sha256": "60df4a515178230aa952d9f64f6215aea4bd95ab2f05e31e484cf9b887e3f793",
        "records": 14591,
        "grouping": "One trace per wiki page, in published revision sequence; not an agent run. Bodies are full saved snapshots, not new messages or diffs.",
    },
    "swarmtraces": {
        "url": "https://swarmtraces.org/data/final/redacted.jsonl.gz",
        "report": "https://swarmtraces.org/",
        "sha256": "91e9158487a63acb12e54faa8490c4a23f664e1650c947a87d270d2022b0451e",
        "records": 189579,
        "grouping": "One trace per reconstruction root and its children, in published order; not an agent run, chronology, or proof of execution.",
    },
}
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_EXPANDED_BYTES = 160 * 1024 * 1024


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def digest_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_archive(stream, path):
    """Bound downloads even if the server omits or misstates Content-Length."""
    size = 0
    with path.open("wb") as output:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            if size > MAX_ARCHIVE_BYTES:
                raise ValueError("Source archive exceeds the download limit")
            output.write(chunk)


def string(row, key, empty=False):
    value = row.get(key)
    if not isinstance(value, str) or (not value and not empty):
        raise ValueError(f"Expected string {key}")
    return value


def normalize(source, row, roots, sequences):
    """Allowlist evidence and source metadata. Researcher annotations stay raw."""
    if not isinstance(row, dict):
        raise ValueError("Source record must be an object")
    if source == "wiki":
        record_id = string(row, "rev_id")
        group = string(row, "page_id")
        text = string(row, "body", empty=True)
        sequence = row.get("seq")
        if type(sequence) is not int or sequence < 1 or sequence <= sequences.get(group, 0):
            raise ValueError("Wiki revision sequence must increase within each page")
        sequences[group] = sequence
        metadata = {key: string(row, key) for key in (
            "wiki", "name", "time", "time_grade", "winning_clock", "write_date", "body_encoding")}
        uncertainty = row.get("uncertainty_seconds")
        if type(uncertainty) is not int or uncertainty < 0:
            raise ValueError("Expected nonnegative uncertainty_seconds")
        metadata.update(seq=sequence, label=string(row, "label", empty=True),
                        uncertainty_seconds=uncertainty)
        metadata.update(page_id=group, record_id=record_id, source_kind="wiki_revision")
        kind, field = "wiki_revision", "body"
    else:
        record_id = string(row, "id")
        text = string(row, "text", empty=True)
        kind = string(row, "kind")
        if kind not in {"payload", "response", "recovered_text"}:
            raise ValueError(f"Unknown source kind: {kind}")
        if "parent_id" not in row or "time_utc" not in row:
            raise ValueError("Expected parent_id and time_utc, including explicit nulls")
        timestamp = row["time_utc"]
        if timestamp is not None and (not isinstance(timestamp, str) or not timestamp):
            raise ValueError("Expected nullable string time_utc")
        parent = row["parent_id"]
        if parent is not None and (not isinstance(parent, str) or parent not in roots):
            raise ValueError("Parent must reference an earlier source record")
        group = roots[parent] if parent is not None else record_id
        metadata = {"record_id": record_id, "source_kind": kind,
                    "parent_id": parent, "cite": string(row, "cite"),
                    "time_utc": row.get("time_utc")}
        field = "text"
    if record_id in roots:
        raise ValueError(f"Duplicate source record: {record_id}")
    roots[record_id] = group
    # Cuts omit empty bodies; retain their known length as a derived source fact.
    metadata["text_characters"] = len(text)
    return record_id, group, kind, field, text, metadata


def build_dataset(source, archive, output, limit):
    """Stream source text; retain only identity/group indexes in memory."""
    spec = SOURCES[source]
    roots, sequences, selected = {}, {}, set()
    kinds, selected_kinds = Counter(), Counter()
    digest = hashlib.sha256()
    expanded_bytes = records = chosen = 0
    with gzip.open(archive, "rb") as raw, (output / "logs.jsonl").open("w", encoding="utf-8") as logs, \
            (output / "source_records.jsonl").open("w", encoding="utf-8") as mapping:
        while True:
            # A corrupt gzip cannot expand a single line beyond the total budget.
            line = raw.readline(MAX_EXPANDED_BYTES - expanded_bytes + 1)
            if not line:
                break
            expanded_bytes += len(line)
            if expanded_bytes > MAX_EXPANDED_BYTES:
                raise ValueError("Expanded source exceeds the size limit")
            digest.update(line)
            records += 1
            record_id, group, kind, field, text, metadata = normalize(
                source, json.loads(line), roots, sequences)
            kinds[kind] += 1
            if limit is None or len(selected) < limit:
                selected.add(group)
            if group not in selected:
                continue
            chosen += 1
            selected_kinds[kind] += 1
            trace_id = f"{source}:{group}"
            event_id = f"{source}:{record_id}"
            metadata_id = event_id + ":metadata"
            # Metadata is separate so every body offset still addresses original text.
            common = {"trace_id": trace_id, "agent_id": "unknown"}
            logs.write(encode({**common, "event_id": metadata_id,
                               "role": "source_metadata", "text": encode(metadata)}) + "\n")
            logs.write(encode({**common, "event_id": event_id,
                               "role": kind, "text": text}) + "\n")
            mapping.write(encode({"event_id": event_id, "metadata_event_id": metadata_id,
                                  "source_line": records, "source_record_id": record_id,
                                  "source_text_field": field,
                                  "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}) + "\n")
    if digest.hexdigest() != spec["sha256"]:
        raise ValueError("Source checksum differs from the pinned export; review upstream changes")
    if records != spec["records"]:
        raise ValueError("Source record count differs from the pinned export")
    if limit is not None and len(selected) < limit:
        raise ValueError(f"Requested {limit} groups, source has only {len(selected)}")
    provenance = {
        "source": source, "source_url": spec["url"], "report_url": spec["report"],
        "prepared_at_utc": datetime.now(timezone.utc).isoformat(),
        "raw_path": "raw/source.jsonl.gz", "source_sha256": digest.hexdigest(),
        "archive_sha256": digest_file(archive), "archive_bytes": archive.stat().st_size,
        "expanded_bytes": expanded_bytes, "source_records": records,
        "source_groups": len(set(roots.values())), "source_kinds": dict(kinds),
        "selected_records": chosen, "selected_kinds": dict(selected_kinds),
        "traces": len(selected), "events": chosen * 2,
        "selection": "All groups" if limit is None else f"First {limit} groups encountered, with all their records; not a random or representative sample",
        "grouping": spec["grouping"],
        "normalization": "Verbatim publisher-redacted body/text plus separate allowlisted metadata events. text_characters is the Python Unicode character count of the published body/text, including zero for an explicitly empty body. Actor unknown. Excludes tags, change summaries, inferred relations, rounds and other annotations. Source labels and clocks remain unverified observations.",
        "license": "No explicit dataset license located; retain publisher redactions and keep downloaded data local, not in Git.",
        "evaluation": "Unlabeled partial public evidence, not ground truth or complete trajectories. No gold labels are generated.",
        "logs_sha256": digest_file(output / "logs.jsonl"),
        "source_records_sha256": digest_file(output / "source_records.jsonl"),
        "adapter_sha256": digest_file(Path(__file__)),
    }
    (output / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    return provenance


def fetch_dataset(source, output, limit=3, archive=None):
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("limit must be positive, or None for all groups")
    output = Path(output)
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError(f"Output must be absent or an empty directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Publish only after the complete export, including unselected records, validates.
    with tempfile.TemporaryDirectory(prefix=".public-traces-", dir=output.parent) as temporary:
        stage = Path(temporary) / "dataset"
        (stage / "raw").mkdir(parents=True)
        raw_path = stage / "raw/source.jsonl.gz"
        if archive is not None:
            with Path(archive).open("rb") as stream:
                copy_archive(stream, raw_path)
        else:
            request = urllib.request.Request(SOURCES[source]["url"], headers={"User-Agent": "minimal-analytics-research"})
            with urllib.request.urlopen(request, timeout=60) as stream:
                copy_archive(stream, raw_path)
        provenance = build_dataset(source, raw_path, stage, limit)
        if output.exists():
            output.rmdir()  # Fails rather than replacing anything added meanwhile.
        stage.rename(output)
    return {key: provenance[key] for key in ("source", "source_records", "selected_records", "traces", "events")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=SOURCES)
    parser.add_argument("--output", type=Path, required=True)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--limit", type=int, default=3, help="Complete page/root groups to import (default: 3)")
    selection.add_argument("--all", action="store_true", help="Import all groups; still makes no model calls")
    parser.add_argument("--archive", type=Path, help="Use a local gzip export; the same pinned checksum is required")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    print(json.dumps(fetch_dataset(args.source, args.output, None if args.all else args.limit, args.archive)))


if __name__ == "__main__":
    main()
