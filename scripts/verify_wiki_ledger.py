#!/usr/bin/env python3
"""Independently reconstruct wiki targets and verify the complete context ledger.

This verifier intentionally does not import study_wiki or reuse its selectors,
target builders, clock predicates or metric functions. It checks observable
relationships and source access, not semantic relevance or interpretation.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import re


METHODS = ("chronological", "lexical", "linked")
FAMILIES = ("previous_page_revision", "previous_label_other_page", "literal_page_reference")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def earlier_clock(candidate, anchor):
    return candidate["_time"] + candidate["uncertainty_seconds"] < anchor["_time"] - anchor["uncertainty_seconds"]


def verify(raw_root, ledger, expected_results):
    raw_root, ledger, expected_results = Path(raw_root), Path(ledger), Path(expected_results)
    source = raw_root / "revisions.jsonl"
    if source.exists():
        content = source.read_bytes()
    else:
        content = gzip.decompress((raw_root / "revisions.jsonl.gz").read_bytes())
    rows = [json.loads(line) for line in content.splitlines()]
    by_id = {row["rev_id"]: row for row in rows}
    require(len(by_id) == len(rows), "Duplicate source revision IDs")
    expected = json.loads(expected_results.read_text())
    input_hash = hashlib.sha256(content).hexdigest()
    require(expected["input_sha256"]["revisions.jsonl"] == input_hash, "Source fingerprint mismatch")
    ledger_hash = hashlib.sha256(ledger.read_bytes()).hexdigest()
    require(ledger_hash == expected["case_ledger_sha256"], "Case ledger fingerprint mismatch")
    budget = expected["retrieval"]["budget_source_characters_per_anchor"]
    require(type(budget) is int and budget > 0, "Invalid expected source-character budget")
    by_page, by_label, names = defaultdict(list), defaultdict(list), defaultdict(set)
    for row in rows:
        stamp = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
        require(stamp.tzinfo is not None, "Source timestamp lacks timezone")
        row["_time"] = stamp.timestamp()
        by_page[row["page_id"]].append(row)
        if row["label"]:
            by_label[row["label"]].append(row)
        if re.fullmatch("[A-Za-z0-9_]+", row["name"]):
            names[row["name"]].add(row["page_id"])
    totals = {mode: Counter() for mode in METHODS}
    metrics = {mode: {family: Counter() for family in FAMILIES} for mode in METHODS}
    seen, checks, raw_targets, empty_targets = set(), Counter(), Counter(), Counter()
    with ledger.open() as stream:
        for line in stream:
            case = json.loads(line)
            anchor_id = case["anchor_revision_id"]
            require(anchor_id in by_id and anchor_id not in seen, "Unknown or duplicate anchor")
            seen.add(anchor_id)
            anchor = by_id[anchor_id]
            require(set(case["selected"]) == set(METHODS), "Missing or unexpected selection method")
            # Reconstruct target sets independently from the raw snapshot fields.
            targets = {}
            previous = [row for row in by_page[anchor["page_id"]] if row["seq"] < anchor["seq"]]
            if previous:
                targets[FAMILIES[0]] = {max(previous, key=lambda row: row["seq"])["rev_id"]}
            candidates = ([row for row in by_label[anchor["label"]]
                           if row["page_id"] != anchor["page_id"] and earlier_clock(row, anchor)]
                          if anchor["label"] else [])
            if candidates:
                targets[FAMILIES[1]] = {max(candidates, key=lambda row: (row["_time"], row["rev_id"]))["rev_id"]}
            mentions = set()
            for match in re.finditer("[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)?", anchor["body"]):
                word, page = match.group(0), None
                if "/" in word and word in by_page:
                    page = word
                elif word in names:
                    local = anchor["wiki"] + "/" + word
                    if local in by_page:
                        page = local
                    elif len(names[word]) == 1:
                        page = next(iter(names[word]))
                if page and page != anchor["page_id"]:
                    mentions.add(page)
            references = set()
            for page in mentions:
                candidates = [row for row in by_page[page] if earlier_clock(row, anchor)]
                if candidates:
                    references.add(max(candidates, key=lambda row: row["seq"])["rev_id"])
            if references:
                targets[FAMILIES[2]] = references
            for family in list(targets):
                raw_targets[family] += len(targets[family])
                nonempty = {rid for rid in targets[family] if by_id[rid]["body"]}
                empty_targets[family] += len(targets[family]) - len(nonempty)
                if nonempty:
                    targets[family] = nonempty
                else:
                    del targets[family]
            require(all(len(ids) == len(set(ids)) for ids in case["targets"].values()), "Duplicate target IDs")
            require(targets == {family: set(ids) for family, ids in case["targets"].items()},
                    f"Target mismatch at {anchor_id}")
            for mode in METHODS:
                selected, used = {}, 0
                for span in case["selected"][mode]:
                    rid = span["revision_id"]
                    require(rid in by_id and rid not in selected, "Unknown or duplicate selected revision")
                    row, lo, hi = by_id[rid], span["start"], span["end"]
                    require(type(lo) is int and type(hi) is int and 0 <= lo < hi <= len(row["body"]),
                            "Selected span exceeds source bounds")
                    require(lo == 0, "Selector ledger no longer uses documented exact prefixes")
                    selected[rid] = hi - lo
                    used += hi - lo
                    checks["selected_spans"] += 1
                    if row["page_id"] == anchor["page_id"]:
                        require(row["seq"] < anchor["seq"], "Future local revision sequence")
                        checks["same_page_sequence_spans"] += 1
                        if not earlier_clock(row, anchor):
                            checks["same_page_sequence_overlapping_clocks"] += 1
                    else:
                        require(earlier_clock(row, anchor), "Future or overlapping cross-page clock interval")
                        checks["strictly_earlier_cross_page_spans"] += 1
                require(used <= budget, "Per-context source-character budget exceeded")
                totals[mode].update(anchors=1, selected_characters=used, selected_documents=len(selected),
                                    empty_selections=not selected)
                for family, ids in targets.items():
                    hits = ids & selected.keys()
                    full = {rid for rid in hits if selected[rid] == len(by_id[rid]["body"])}
                    chars = sum(len(by_id[rid]["body"]) for rid in ids)
                    metrics[mode][family].update(cases=1, targets=len(ids), target_characters=chars,
                        selected_targets=len(hits), fully_selected_targets=len(full),
                        covered_target_characters=sum(selected[rid] for rid in hits),
                        all_targets_selected=len(hits) == len(ids), all_targets_fully_selected=len(full) == len(ids),
                        cases_targets_fit_budget=chars <= budget,
                        cases_fit_and_fully_selected=chars <= budget and len(full) == len(ids))
    require(seen == by_id.keys(), "Ledger does not cover every source revision")
    require(len(seen) == expected["retrieval"]["anchors"], "Anchor denominator mismatch")
    for mode in METHODS:
        require(dict(totals[mode]) == expected["retrieval"]["methods"][mode]["totals"], f"Total mismatch for {mode}")
        for family, values in metrics[mode].items():
            target = expected["retrieval"]["methods"][mode]["families"][family]
            recorded_counts = {key: value for key, value in target.items()
                               if key not in {"target_recall", "full_target_recall", "complete_context_rate"}}
            require(recorded_counts == dict(values), f"Metric count mismatch: {mode}/{family}")
            for metric, numerator, denominator in (
                    ("target_recall", "selected_targets", "targets"),
                    ("full_target_recall", "fully_selected_targets", "targets"),
                    ("complete_context_rate", "all_targets_fully_selected", "cases")):
                rate = values[numerator] / values[denominator] if values[denominator] else None
                require(target[metric] == rate, f"Rate mismatch: {mode}/{family}/{metric}")
    return {"status": "all checks passed", "verified_anchors": len(seen),
        "raw_structural_targets": dict(raw_targets), "excluded_empty_targets": dict(empty_targets),
        "checks": dict(checks), "violations": {key: 0 for key in (
            "duplicate_anchors", "target_mismatches", "source_span_bounds", "per_context_character_budget",
            "future_local_sequence", "future_or_overlapping_cross_page_clocks", "metric_mismatches")},
        "totals": {mode: dict(values) for mode, values in totals.items()},
        "metrics": {mode: {family: dict(values) for family, values in groups.items()} for mode, groups in metrics.items()},
        "source_revisions_sha256": input_hash, "ledger_sha256": ledger_hash,
        "expected_results_sha256": hashlib.sha256(expected_results.read_bytes()).hexdigest(),
        "verifier_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "method": "Independent implementation; no import of study_wiki. Every target reconstructed from raw revisions; all selected spans, clocks, budgets and metric totals rechecked from the complete case ledger."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--expected-results", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = verify(args.raw_root, args.ledger, args.expected_results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"status": report["status"], "verified_anchors": report["verified_anchors"],
                      "checks": report["checks"], "output": str(args.output)}))


if __name__ == "__main__":
    main()
