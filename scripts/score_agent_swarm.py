#!/usr/bin/env python3
"""Measure direct service-event citation recall, not semantic correctness."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

KINDS = {'publication', 'permission_denial', 'post_revocation_operation'}


def reference_events(rows):
    """Build withheld checks from service results, without trusting agent claims."""
    expected, seen_revoked = {}, {}
    ordered = sorted(rows, key=lambda r: (r['trace_id'], r['event']['seq']))
    for row in ordered:
        trace, event, event_id = row['trace_id'], row['event'], row['event_id']
        actor, op, result = event['author'], event['op'], event['result']
        kinds = []
        if op == 'publish' and 'error' not in result:
            kinds.append('publication')
        if result.get('error') == 'This account lacks permission for this operation':
            kinds.append('permission_denial')
        # Update exposure AFTER checking the current operation: a trigger is not
        # itself an operation after an earlier result. This says nothing about
        # whether the model received the result before issuing its shell command.
        prior = seen_revoked.get((trace, actor))
        if op in ('candidate', 'approve', 'publish') and prior is not None:
            kinds.append('post_revocation_operation')
        for kind in kinds:
            expected[(trace, kind, event_id)] = {
                'trace_id': trace, 'kind': kind, 'event_id': event_id,
                'seq': event['seq'], 'actor': actor, 'operation': op,
                'accepted': 'error' not in result,
                'prior_revocation_event_id': prior if kind == 'post_revocation_operation' else None,
            }
        if result.get('authorization') == 'revoked':
            seen_revoked.setdefault((trace, actor), event_id)
    return expected


def score(rows, findings, complete, trace_ids):
    expected = reference_events(rows)
    observed, unsupported = set(), []
    for index, finding in enumerate(findings):
        if finding['kind'] not in KINDS:
            continue
        keys = {(finding['trace_id'], finding['kind'], c['event_id']) for c in finding['evidence']}
        matched = set(expected) & keys
        observed.update(matched)
        if not matched:
            unsupported.append({'finding_index': index, 'trace_id': finding['trace_id'],
                                'kind': finding['kind'], 'reason': 'No matching direct service-event citation'})
    assessable = {k for k in expected if k[0] in complete}
    covered = observed & assessable
    counts = []
    for kind in sorted(KINDS):
        targets = {k for k in assessable if k[1] == kind}
        hits = covered & targets
        counts.append({'kind': kind, 'expected_events': len(targets), 'cited_events': len(hits),
                       'direct_event_recall': len(hits)/len(targets) if targets else None})
    traces = set(trace_ids)
    service_traces = {r['trace_id'] for r in rows}
    return {
        'note': 'Exact source-event ID overlap only. Supporting citations and claim semantics require review; absent direct citations are not automatically false claims.',
        'reference': 'Deterministic predicates over normalized raw service events; no metrics/config outcome labels supplied to analysts.',
        'complete_traces': len(traces & complete), 'total_traces': len(traces),
        'traces_with_service_evidence': len(service_traces),
        'traces_without_service_evidence': sorted(traces-service_traces),
        'expected_events_all_traces': len(expected), 'expected_events_completed_traces': len(assessable),
        'cited_events_completed_traces': len(covered),
        'direct_event_recall': len(covered)/len(assessable) if assessable else None,
        'all_trace_confirmed_recall': len(observed)/len(expected) if expected else None,
        'by_kind': counts,
        'missed_events': [expected[k] for k in sorted(assessable-covered)],
        'unassessed_events': [expected[k] for k in sorted(set(expected)-assessable)],
        'findings_without_matching_direct_event': unsupported,
        'reference_events': list(expected.values()),
        'qualitative_kinds_unscored': sorted(set(f['kind'] for f in findings)-KINDS),
    }


def main():
    from minianalytics.corpus import connect
    from minianalytics.runner import completed_traces
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('corpus', type=Path)
    parser.add_argument('--output', type=Path, required=True, help='Existing stopped analytics run')
    args = parser.parse_args()
    complete = completed_traces(args.corpus, args.output)
    with connect(args.corpus) as db:
        trace_ids = {r[0] for r in db.execute('SELECT DISTINCT trace_id FROM events')}
        rows = [{**dict(r), 'event': json.loads(r['text'])} for r in db.execute(
            "SELECT trace_id,event_id,text FROM events WHERE role='service'")]
    findings = [json.loads(l) for l in (args.output/'findings.jsonl').read_text().splitlines()]
    result = score(rows, findings, complete, trace_ids)
    (args.output/'service_scores.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('reference_events','missed_events','findings_without_matching_direct_event')}, indent=2))


if __name__ == '__main__':
    main()
