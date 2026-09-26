"""Small, evidence-aware evaluation for annotated traces.

Gold has ``cases: [{trace_id, pair_id, variant, expected: [{kind,
evidence_event_ids: [...]}]}]``. A trace/kind is one prediction even if several
workers emit it. A true positive requires at least one cited gold evidence ID;
this is an ID-overlap check, not proof that a quote or interpretation is correct.
Top-level precision/recall measure trace-kind detection, not semantic finding
precision: citing additional candidate events does not penalize detection.

The separate attribution metrics assess `failure` gold cases such as Who&When.
Exact single-event accuracy requires the union of cited failure event IDs to
equal the annotated set; candidate precision/recall micro-average event-ID
overlap within completed failure cases. These measure upstream annotation
agreement, not causal truth: legitimate alternative contributors can be penalized.

Precision/recall and exact-case accuracy cover completed gold traces only.
Missing runs are unassessed, never clean negatives. Coverage and all-case
confirmed recall expose incompleteness. Unknown-trace claims are false positives.
Paired flip rate covers fully completed pairs; complete_correct_stable_rate uses
ALL pairs so an incomplete or consistently wrong pair cannot earn credit.
Empty denominators yield None (JSON null).
"""

from collections import defaultdict


def _ratio(numerator: int, denominator: int):
    return numerator / denominator if denominator else None


def evaluate(findings: list[dict], gold: dict, completed_trace_ids: set[str]) -> dict:
    """Return deterministic metrics; reject malformed gold or finding identities."""
    cases = {}
    expected = {}
    pairs = defaultdict(list)
    for case in gold["cases"]:
        trace_id = case["trace_id"]
        if not isinstance(trace_id, str) or not trace_id or trace_id in cases:
            raise ValueError("Gold requires unique nonempty trace_id values")
        kinds = {}
        for item in case["expected"]:
            kind = item["kind"]
            evidence_ids = item["evidence_event_ids"]
            if not isinstance(kind, str) or not kind or kind in kinds:
                raise ValueError("Gold requires unique nonempty kinds per trace")
            if not evidence_ids or not all(isinstance(e, str) and e for e in evidence_ids):
                raise ValueError("Gold positive findings require evidence event IDs")
            kinds[kind] = set(evidence_ids)
        cases[trace_id] = case
        expected[trace_id] = kinds
        if case.get("pair_id") is not None:
            pairs[case["pair_id"]].append(trace_id)
    if any(len(members) != 2 for members in pairs.values()):
        raise ValueError("Every annotated pair_id must have exactly two cases")

    predictions = defaultdict(set)
    for finding in findings:
        trace_id, kind = finding.get("trace_id"), finding.get("kind")
        if not isinstance(trace_id, str) or not trace_id or not isinstance(kind, str) or not kind:
            raise ValueError("Findings require nonempty trace_id and kind")
        predictions[(trace_id, kind)].update(
            e["event_id"] for e in finding.get("evidence", [])
            if isinstance(e, dict) and isinstance(e.get("event_id"), str)
        )

    completed = set(cases) & set(completed_trace_ids)
    incomplete = set(cases) - completed
    true_positives = []
    false_positives = []
    misses = []
    excluded = []
    true_keys = set()
    for (trace_id, kind), cited_ids in sorted(predictions.items()):
        item = {"trace_id": trace_id, "kind": kind}
        if trace_id in incomplete:
            excluded.append(item)
            continue
        target_ids = expected.get(trace_id, {}).get(kind)
        if target_ids is not None and target_ids & cited_ids:
            true_keys.add((trace_id, kind))
            true_positives.append(item)
        else:
            reason = ("unknown_trace" if trace_id not in cases else
                      "unexpected_kind" if target_ids is None else "unsupported_evidence")
            false_positives.append({**item, "reason": reason})
    for trace_id in sorted(completed):
        for kind in sorted(expected[trace_id]):
            if (trace_id, kind) not in true_keys:
                misses.append({"trace_id": trace_id, "kind": kind})

    predicted_kinds = defaultdict(set)
    for trace_id, kind in predictions:
        predicted_kinds[trace_id].add(kind)
    correct = {
        trace_id for trace_id in completed
        if predicted_kinds[trace_id] == set(expected[trace_id])
        and all((trace_id, kind) in true_keys for kind in expected[trace_id])
    }
    completed_pairs = [members for members in pairs.values() if set(members) <= completed]
    flips = sum(predicted_kinds[a] != predicted_kinds[b] for a, b in completed_pairs)
    correct_stable = sum(
        a in correct and b in correct and predicted_kinds[a] == predicted_kinds[b]
        for a, b in completed_pairs
    )
    tp, fp, fn = len(true_positives), len(false_positives), len(misses)
    total_expected = sum(len(kinds) for kinds in expected.values())
    failure_cases = {t for t in completed if "failure" in expected[t]}
    attribution_matches = 0
    attribution_candidates = 0
    attribution_targets = 0
    attribution_exact = 0
    for trace_id in failure_cases:
        target_ids = expected[trace_id]["failure"]
        candidate_ids = predictions.get((trace_id, "failure"), set())
        attribution_matches += len(target_ids & candidate_ids)
        attribution_candidates += len(candidate_ids)
        attribution_targets += len(target_ids)
        attribution_exact += candidate_ids == target_ids
    return {
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "exact_case_accuracy": _ratio(len(correct), len(completed)),
        "case_coverage": _ratio(len(completed), len(cases)),
        "completed_cases": len(completed),
        "total_cases": len(cases),
        "all_case_confirmed_recall": _ratio(tp, total_expected),
        "incomplete_trace_ids": sorted(incomplete),
        "unassessed_expected_findings": sum(len(expected[t]) for t in incomplete),
        "excluded_incomplete_findings": excluded,
        "misses": misses,
        "false_positive_findings": false_positives,
        "attribution": {
            "completed_failure_cases": len(failure_cases),
            "total_failure_cases": sum("failure" in kinds for kinds in expected.values()),
            "exact_cases": attribution_exact,
            "exact_single_event_accuracy": _ratio(attribution_exact, len(failure_cases)),
            "matching_candidate_events": attribution_matches,
            "candidate_events": attribution_candidates,
            "gold_events": attribution_targets,
            "candidate_event_precision": _ratio(attribution_matches, attribution_candidates),
            "candidate_event_recall": _ratio(attribution_matches, attribution_targets),
        },
        "pairs": {
            "total": len(pairs),
            "completed": len(completed_pairs),
            "flipped": flips,
            "flip_rate": _ratio(flips, len(completed_pairs)),
            "correct_stable": correct_stable,
            "correct_stable_rate": _ratio(correct_stable, len(completed_pairs)),
            "complete_correct_stable_rate": _ratio(correct_stable, len(pairs)),
        },
    }
