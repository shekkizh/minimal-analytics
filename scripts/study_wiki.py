#!/usr/bin/env python3
"""Full wiki census and temporal structural-context retrieval (no model calls).

These targets are deterministic archive relationships, not semantic labels.
The linked selector is deliberately a direct-index reference, not a trained model.
"""
import argparse
from contextlib import nullcontext
from collections import Counter, defaultdict
from datetime import datetime
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import time


TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,}")
LITERAL = re.compile(r"[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)?")
NAME = re.compile(r"[A-Za-z0-9_]+\Z")
STOP = frozenset("the and for are with this that from have will not can was you your our but all has its into use also http https www com org net html wiki page agent data api json true false null none".split())
FAMILIES = ("previous_page_revision", "previous_label_other_page", "literal_page_reference")
MODES = ("chronological", "lexical", "linked")


def read_rows(root, name):
    path = Path(root) / name
    if not path.exists():
        path = path.with_suffix(path.suffix + ".gz")
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for n, line in enumerate(stream, 1):
            try:
                value = json.loads(line)
            except ValueError as error:
                raise ValueError(f"{path.name}:{n}: invalid JSON") from error
            if not isinstance(value, dict):
                raise ValueError(f"{path.name}:{n}: expected object")
            yield value


def expanded_hash(root, name):
    path = Path(root) / name
    if not path.exists():
        path = path.with_suffix(path.suffix + ".gz")
    opener = gzip.open if path.suffix == ".gz" else open
    digest = hashlib.sha256()
    with opener(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Revision time must be an ISO timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Revision time must include a timezone")
    return parsed.timestamp()


def validate(revisions):
    ids, positions = set(), set()
    for row in revisions:
        for key in ("rev_id", "page_id", "name", "wiki"):
            if not isinstance(row.get(key), str) or not row[key]:
                raise ValueError(f"Expected nonempty {key}")
        if row["rev_id"] in ids:
            raise ValueError("Duplicate revision ID")
        ids.add(row["rev_id"])
        if not isinstance(row.get("body"), str) or not isinstance(row.get("label"), str):
            raise ValueError("Revision body and label must be strings")
        if type(row.get("seq")) is not int or row["seq"] < 1:
            raise ValueError("Revision seq must be a positive integer")
        position = (row["page_id"], row["seq"])
        if position in positions:
            raise ValueError("Duplicate page sequence")
        positions.add(position)
        uncertainty = row.get("uncertainty_seconds")
        if type(uncertainty) not in (int, float) or not math.isfinite(uncertainty) or uncertainty < 0:
            raise ValueError("Revision uncertainty_seconds must be finite and nonnegative")
        row["_time"] = timestamp(row.get("time"))
        row["_latest"] = row["_time"] + uncertainty
        row["_earliest"] = row["_time"] - uncertainty


def admissible(candidate, anchor):
    """Known earlier local revision, or strictly nonoverlapping clock intervals."""
    if candidate["page_id"] == anchor["page_id"]:
        return candidate["seq"] < anchor["seq"]
    return candidate["_latest"] < anchor["_earliest"]


def tokens(body):
    return {word for word in TOKEN.findall(body.lower()) if word not in STOP}


def literal_pages(row, by_name, by_id):
    """Exact name tokens are retrieval hints, never asserted communication links."""
    result, ambiguous = set(), 0
    for token in set(LITERAL.findall(row["body"])):
        if "/" in token and token in by_id:
            target = token
        elif token in by_name:
            local = row["wiki"] + "/" + token
            if local in by_id:
                target = local
            elif len(by_name[token]) == 1:
                target = next(iter(by_name[token]))
            else:
                ambiguous += 1
                continue
        else:
            continue
        if target != row["page_id"]:
            result.add(target)
    return result, ambiguous


def select(ranked, revisions, anchor, budget):
    """Ordered exact prefixes; the final document can be partially selected."""
    selected, seen, used = {}, set(), 0
    for index in ranked:
        if index in seen:
            continue
        seen.add(index)
        row = revisions[index]
        if not admissible(row, anchor):
            continue
        take = min(len(row["body"]), budget - used)
        if take:
            selected[index] = take
            used += take
        if used == budget:
            break
    return selected, used


def _summary(counter):
    return [{"value": key, "count": value} for key, value in counter.most_common(10)]


def census(revisions, pages, events, labels):
    page_groups = defaultdict(list)
    for row in revisions:
        page_groups[row["page_id"]].append(row)
    same_page_adjacent, previous_missing, time_inversions, inserted = 0, 0, 0, 0
    hashes, hash_chars = Counter(), {}
    for row in revisions:
        digest = hashlib.sha256(row["body"].encode()).hexdigest()
        hashes[digest] += 1
        hash_chars[digest] = len(row["body"])
        # The published hunk indexes use split("\n"), including an empty final
        # line. Python splitlines() drops that row and also splits other controls.
        lines = row["body"].split("\n")
        lines = [line + ("\n" if i + 1 < len(lines) else "") for i, line in enumerate(lines)]
        for hunk in row.get("hunks", []):
            if hunk["op"] in ("insert", "replace"):
                lo, hi = hunk["b0"], hunk["b1"]
                if type(lo) is not int or type(hi) is not int or not 0 <= lo <= hi <= len(lines):
                    raise ValueError("Invalid source hunk")
                inserted += sum(map(len, lines[lo:hi]))
    for rows in page_groups.values():
        rows.sort(key=lambda row: row["seq"])
        previous_missing += rows[0]["seq"] != 1
        for a, b in zip(rows, rows[1:]):
            same_page_adjacent += a["body"] == b["body"]
            time_inversions += a["_time"] > b["_time"]
    actor_counts = Counter(row["label"] for row in revisions if row["label"])
    marked_human = {row["label"] for row in labels if row.get("is_human_handle")}
    page_counts = Counter(row["page_id"] for row in revisions)
    event_ids = {row["event_id"] for row in events}
    if len(event_ids) != len(events):
        raise ValueError("Duplicate event ID")
    revision_ids = {row["rev_id"] for row in revisions}
    linked_saves = [row.get("revision_ref") for row in events if row["event_type"] == "save"]
    source_chars = sum(len(row["body"]) for row in revisions)
    return {
        "revisions": len(revisions), "pages_with_revisions": len(page_groups),
        "page_catalog_rows": len(pages), "label_catalog_rows": len(labels),
        "nonempty_distinct_labels": len(actor_counts), "empty_label_revisions": sum(not row["label"] for row in revisions),
        "catalog_marked_human_handles": len(marked_human),
        "revisions_with_catalog_marked_human_handles": sum(row["label"] in marked_human for row in revisions),
        "empty_body_revisions": sum(not row["body"] for row in revisions),
        "source_characters": source_chars, "source_utf8_bytes": sum(len(row["body"].encode()) for row in revisions),
        "max_revision_characters": max((len(row["body"]) for row in revisions), default=0),
        "unique_body_hashes": len(hashes), "globally_repeated_body_occurrences": sum(count - 1 for count in hashes.values()),
        "unique_body_characters": sum(hash_chars.values()),
        "consecutive_identical_page_snapshots": same_page_adjacent,
        "source_hunk_inserted_or_replaced_characters": inserted,
        "source_hunk_character_fraction": inserted / source_chars if source_chars else None,
        "pages_missing_initial_revision": previous_missing, "page_sequence_clock_inversions": time_inversions,
        "clock_grades": dict(Counter(row.get("time_grade") for row in revisions)),
        "uncertainty_seconds": dict(Counter(str(row["uncertainty_seconds"]) for row in revisions)),
        "date_range": [min((row["time"] for row in revisions), default=None), max((row["time"] for row in revisions), default=None)],
        "revision_dates": dict(sorted(Counter(row["time"][:10] for row in revisions).items())),
        "wiki_revisions": dict(Counter(row["wiki"] for row in revisions)),
        "event_types": dict(Counter(row["event_type"] for row in events)),
        "saves_with_missing_revision": sum(ref not in revision_ids for ref in linked_saves),
        "revisions_without_save": len(revision_ids - set(linked_saves)),
        "top_pages": _summary(page_counts), "top_labels": _summary(actor_counts),
        "multi_label_pages": sum(len({row["label"] for row in rows if row["label"]}) > 1 for rows in page_groups.values()),
        "notes": ["Labels are archive strings, not authenticated agent identities.",
                  "Snapshots repeat previously saved text. Insert/replace hunk totals measure edit churn, not original authorship or independent messages.",
                  "Save events and revision rows describe the same saved artifacts and must not be counted as independent actions.",
                  "Cross-page clocks have source uncertainty; observed sequence and shared labels do not establish exposure or causation."]}


def benchmark(revisions, budget=24000, query_chars=4000, max_query_terms=48, case_stream=None):
    if budget < 1 or query_chars < 1 or max_query_terms < 1:
        raise ValueError("Budgets and max_query_terms must be positive")
    n = len(revisions)
    ordered = sorted(range(n), key=lambda i: (revisions[i]["_time"], revisions[i]["page_id"], revisions[i]["seq"]))
    by_name, by_page, by_label = defaultdict(set), defaultdict(list), defaultdict(list)
    for i in ordered:
        row = revisions[i]
        if NAME.fullmatch(row["name"]):
            by_name[row["name"]].add(row["page_id"])
        by_page[row["page_id"]].append(i)
        if row["label"]:
            by_label[row["label"]].append(i)
    by_id = set(by_page)
    sequence_prior = {}
    for members in by_page.values():
        members.sort(key=lambda i: revisions[i]["seq"])
        for prior, anchor in zip(members, members[1:]):
            sequence_prior[anchor] = prior
    # Each selector receives raw query evidence/metadata only. Evaluation targets
    # are derived below, after selection; linked access intentionally mirrors the
    # observable relationships and is an index-reference ceiling, not discovery.
    postings, lengths = defaultdict(list), {}
    available, active_pages, active_labels = [], defaultdict(list), defaultdict(list)
    latest_order = sorted(ordered, key=lambda i: (revisions[i]["_latest"], revisions[i]["rev_id"]))
    pointer = 0
    scores = {mode: {family: Counter() for family in FAMILIES} for mode in MODES}
    method_totals = {mode: Counter() for mode in MODES}
    exclusions, graph_counts, examples = Counter(), Counter(), []
    selections_digest = hashlib.sha256()
    for count, anchor_index in enumerate(ordered):
        anchor = revisions[anchor_index]
        while pointer < n and revisions[latest_order[pointer]]["_latest"] < anchor["_earliest"]:
            i = latest_order[pointer]
            pointer += 1
            row = revisions[i]
            available.append(i)
            active_pages[row["page_id"]].append(i)
            if row["label"]:
                active_labels[row["label"]].append(i)
            terms = tokens(row["body"])
            lengths[i] = math.sqrt(max(len(terms), 1))
            for token in terms:
                postings[token].append(i)
        # Page-local sequence is admissible even when clock intervals overlap or
        # clocks disagree; it does not license ordering other pages by label.
        local_prior = [i for i in by_page[anchor["page_id"]] if revisions[i]["seq"] < anchor["seq"]]
        chronological = sorted(set(available) | set(local_prior), key=lambda i: (revisions[i]["_time"], revisions[i]["seq"], revisions[i]["rev_id"]), reverse=True)
        pages, ambiguous = literal_pages(anchor, by_name, by_id)
        exclusions["ambiguous_literal_page_name_occurrences"] += ambiguous
        graph_counts["literal_page_hint_edges"] += len(pages)
        graph_counts["anchors_with_literal_page_hints"] += bool(pages)
        linked = []
        if local_prior:
            linked.append(max(local_prior, key=lambda i: revisions[i]["seq"]))
        label_prior = active_labels.get(anchor["label"], []) if anchor["label"] else []
        other_page = max((i for i in label_prior if revisions[i]["page_id"] != anchor["page_id"]),
                         key=lambda i: (revisions[i]["_time"], revisions[i]["rev_id"]), default=None)
        if other_page is not None:
            linked.append(other_page)
        for page in sorted(pages):
            if active_pages.get(page):
                linked.append(max(active_pages[page], key=lambda i: revisions[i]["seq"]))
        linked.extend(chronological)
        query = tokens(anchor["body"][:query_chars])
        local_terms = {i: tokens(revisions[i]["body"]) for i in local_prior if i not in lengths}
        terms = sorted((term for term in query if postings.get(term) or any(term in words for words in local_terms.values())),
                       key=lambda token: (len(postings.get(token, [])), token))[:max_query_terms]
        weights = Counter()
        for term in terms:
            members = postings.get(term, [])
            if not members:
                continue
            weight = math.log((len(available) + 1) / (len(members) + 1)) + 1
            for i in members:
                weights[i] += weight / lengths[i]
        # Include sequence-prior snapshots absent from the strict clock index.
        for i in local_prior:
            if i not in lengths:
                document_terms = local_terms[i]
                weights[i] = sum(math.log((len(available) + 1) / (len(postings.get(term, [])) + 1)) + 1 for term in terms if term in document_terms) / math.sqrt(max(len(document_terms), 1))
        lexical = sorted((i for i in weights if weights[i] > 0), key=lambda i: (-weights[i], -revisions[i]["_time"], revisions[i]["rev_id"]))
        # Source budget is retrieval context only, excluding the shared anchor.
        chosen = {}
        for mode, ranked in zip(MODES, (chronological, lexical, linked)):
            chosen[mode], used = select(ranked, revisions, anchor, budget)
            method_totals[mode].update(anchors=1, selected_characters=used, selected_documents=len(chosen[mode]), empty_selections=not chosen[mode])
            selections_digest.update(json.dumps([anchor["rev_id"], mode, sorted(chosen[mode].items())], separators=(",", ":")).encode())
        targets = {}
        if anchor_index in sequence_prior:
            targets[FAMILIES[0]] = {sequence_prior[anchor_index]}
            graph_counts["page_sequence_edges"] += 1
        else:
            exclusions["no_previous_page_revision"] += 1
        if other_page is not None:
            targets[FAMILIES[1]] = {other_page}
            graph_counts["prior_label_other_page_edges"] += 1
        else:
            exclusions["no_clock_separated_prior_label_other_page"] += 1
        reference_targets = {max(active_pages[page], key=lambda i: revisions[i]["seq"]) for page in pages if active_pages.get(page)}
        exclusions["page_hints_without_clock_separated_prior_revision"] += sum(not active_pages.get(page) for page in pages)
        if reference_targets:
            targets[FAMILIES[2]] = reference_targets
            graph_counts["literal_page_prior_revision_edges"] += len(reference_targets)
        else:
            exclusions["no_literal_page_reference_with_prior_revision"] += 1
        for family in list(targets):
            nonempty = {i for i in targets[family] if revisions[i]["body"]}
            exclusions["empty_target_bodies_" + family] += len(targets[family]) - len(nonempty)
            if nonempty:
                targets[family] = nonempty
            else:
                del targets[family]
                exclusions["cases_without_nonempty_targets_" + family] += 1
        if case_stream is not None:
            case_stream.write(json.dumps({"anchor_revision_id": anchor["rev_id"],
                "targets": {family: sorted(revisions[i]["rev_id"] for i in members) for family, members in targets.items()},
                "selected": {mode: [{"revision_id": revisions[i]["rev_id"], "start": 0, "end": length} for i, length in selected.items()]
                             for mode, selected in chosen.items()}}, separators=(",", ":")) + "\n")
        for family, target_set in targets.items():
            for mode in MODES:
                selected = chosen[mode]
                full = sum(selected.get(i, -1) == len(revisions[i]["body"]) for i in target_set)
                hits = sum(i in selected for i in target_set)
                total_chars = sum(len(revisions[i]["body"]) for i in target_set)
                covered = sum(selected.get(i, 0) for i in target_set)
                scores[mode][family].update(cases=1, targets=len(target_set), target_characters=total_chars,
                    selected_targets=hits, fully_selected_targets=full, covered_target_characters=covered,
                    all_targets_selected=hits == len(target_set), all_targets_fully_selected=full == len(target_set),
                    cases_targets_fit_budget=total_chars <= budget,
                    cases_fit_and_fully_selected=total_chars <= budget and full == len(target_set))
            if len(examples) < 12 and chosen["linked"].keys() >= target_set and not chosen["chronological"].keys() >= target_set:
                examples.append({"anchor_revision_id": anchor["rev_id"], "family": family,
                    "target_revision_ids": sorted(revisions[i]["rev_id"] for i in target_set)})
        if count and count % 2000 == 0:
            print(f"structural retrieval: {count}/{n} anchors", flush=True)
    result = {}
    for mode in MODES:
        families = {}
        for family in FAMILIES:
            values = dict(scores[mode][family])
            targets, cases = values.get("targets", 0), values.get("cases", 0)
            values["target_recall"] = values.get("selected_targets", 0) / targets if targets else None
            values["full_target_recall"] = values.get("fully_selected_targets", 0) / targets if targets else None
            values["complete_context_rate"] = values.get("all_targets_fully_selected", 0) / cases if cases else None
            families[family] = values
        result[mode] = {"totals": dict(method_totals[mode]), "families": families}
    return {"anchors": n, "budget_source_characters_per_anchor": budget,
        "anchor_query_characters_max": query_chars, "max_lexical_query_terms": max_query_terms,
        "source_budget_excludes": "Shared query anchor, metadata serialization, task prompt and output; this is not a token/cost budget.",
        "clock_policy": "Cross-page candidate.latest < anchor.earliest; same-page lower sequence remains admissible independently of timestamps.",
        "literal_matching": "Case-sensitive exact ASCII-word page-name tokens or wiki/name tokens; prefer same wiki, otherwise require unique global name. These are hints, not verified references or reads.",
        "chronological_method": "Most recent admissible revisions first, with an exact prefix of the last selected revision when the character budget is exhausted; this is a recency baseline, not a contiguous raw-stream window.",
        "lexical_method": "Up to 48 rare prefix-query terms; earlier-document IDF weighted binary overlap divided by sqrt(document vocabulary size), no chronological fallback.",
        "linked_method": "Previous same-page sequence, previous nonempty same-label other-page clock-separated revision, latest clock-separated revision of each literal page hint, then chronological fill.",
        "evaluation_scope": "Census of observable structural relationships, not semantic correctness. Linked targets intentionally match direct-index access; high recall measures availability under a budget, not discovery, authenticated identity, exposure or causality.",
        "empty_target_policy": "Zero-character revision targets are excluded from source-context retrieval metrics and counted separately. Raw structural edge totals retain them.",
        "graph": dict(graph_counts), "exclusions": dict(exclusions), "methods": result,
        "literal_name_supported_pages": len({page for members in by_name.values() for page in members}),
        "page_name_vocabulary_scope": "Retrospective catalog of all archive page names; retrieved cross-page content is restricted to nonoverlapping prior clock intervals.",
        "selection_sha256": selections_digest.hexdigest(), "illustrative_differences": examples}


def study(root, budget=24000, query_chars=4000, case_stream=None):
    started = time.monotonic()
    revisions = list(read_rows(root, "revisions.jsonl"))
    validate(revisions)
    result = {"schema_version": 1, "source": "https://collusion.wiki/explorer/download",
        "study_code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "input_sha256": {name: expanded_hash(root, name) for name in ("revisions.jsonl", "pages.jsonl", "events.jsonl", "labels.jsonl")},
        "census": census(revisions, list(read_rows(root, "pages.jsonl")), list(read_rows(root, "events.jsonl")), list(read_rows(root, "labels.jsonl"))),
        "retrieval": benchmark(revisions, budget, query_chars, case_stream=case_stream)}
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=int, default=24000)
    parser.add_argument("--query-chars", type=int, default=4000)
    parser.add_argument("--cases", type=Path, help="Optional IDs/spans-only per-anchor target and selection ledger")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.cases:
        args.cases.parent.mkdir(parents=True, exist_ok=True)
    with args.cases.open("w", encoding="utf-8") if args.cases else nullcontext(None) as case_stream:
        result = study(args.input, args.budget, args.query_chars, case_stream=case_stream)
    if args.cases:
        result["case_ledger_sha256"] = hashlib.sha256(args.cases.read_bytes()).hexdigest()
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"revisions": result["census"]["revisions"], "elapsed_seconds": result["elapsed_seconds"], "output": str(args.output)}))


if __name__ == "__main__":
    main()
