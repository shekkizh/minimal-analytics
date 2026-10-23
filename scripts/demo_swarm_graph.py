#!/usr/bin/env python3
"""Offline synthetic controls for the swarm graph methodology; no model calls.

All relations, labels and origin families are hand-specified. This illustrates
mechanics; it does not measure extraction, clustering or semantic accuracy.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from minianalytics.swarm_graph import Event, Graph, Relation, Seed, Span


def link(source, target, kind, confidence=1.0, origin=None, status='observed'):
    return Relation(source.event_id, target.event_id, kind, status, confidence,
                    (Span(source.event_id, 0, len(source.text), source.text),),
                    max(source.available_at, target.available_at), origin)


def copy_control(copies):
    target = Event('target', 'copy-control', 'An unresolved classification target.')
    opposition = Event('opposition', 'copy-control', 'A competing observation.')
    originals = [Event(f'copy-{i:03}', 'copy-control', 'The same upstream assertion.')
                 for i in range(copies)]
    relations = [link(e, target, 'supports_label', .8, 'shared-source')
                 for e in originals]
    relations.append(link(opposition, target, 'supports_label', .6, 'other-source'))
    seeds = {e.event_id: 'candidate-A' for e in originals}
    seeds[opposition.event_id] = 'candidate-B'
    graph = Graph([target, opposition] + originals, relations)
    score = graph.class_scores(seeds)['target']
    return {'copies_of_one_origin': copies, 'events': len(originals) + 2,
            'relations': len(relations),
            'naive_vote_scores': {'candidate-A': .8 * copies, 'candidate-B': .6},
            'naive_majority_label': 'candidate-A', 'pooled': score}


def new_origin_control():
    target = Event('target', 'new-origin', 'A target with additional evidence.')
    first = Event('first', 'new-origin', 'First recorded observation.')
    second = Event('second', 'new-origin', 'A separately assigned source origin.')
    graph = Graph([target, first, second], [
        link(first, target, 'supports_label', .8, 'origin-1'),
        link(second, target, 'supports_label', .8, 'origin-2')])
    return graph.class_scores({'first': 'candidate-A', 'second': 'candidate-A'})['target']


def workstream_control():
    proposal = Event('proposal', 'workstream', 'Deploy artifact version 2.')
    critique = Event('critique', 'workstream', 'Do not deploy version 2 before review.')
    relations = [link(critique, proposal, 'contradicts', origin='review'),
                 link(proposal, critique, 'same_episode', .9, 'annotation', 'hypothesis')]
    graph = Graph([proposal, critique], relations)
    export = graph.export(include_hypotheses=True)
    return {'projection': export,
            'proposal_class': graph.class_scores({'critique': 'review'})['proposal']}


def prefix_control():
    invocation = Event('invocation', 'prefix', 'Deploy was invoked; result is missing.', 0)
    receipt = Event('receipt', 'prefix', 'The recorded deployment failed.', 4)
    graph = Graph([invocation, receipt], [
        link(receipt, invocation, 'supports_label', 1, 'receipt-origin')])
    seeds = {'receipt': Seed('observed-failure', 4)}
    before = graph.class_scores(seeds, cutoff=3)['invocation']
    after = graph.class_scores(seeds, cutoff=4)['invocation']
    prefix = Graph([invocation], [])
    return {'before_receipt': before, 'after_receipt': after,
            'earlier_export_unchanged': graph.export(cutoff=3) == prefix.export(cutoff=3)}


def demo():
    copies = [copy_control(n) for n in (1, 10, 100)]
    new_origin = new_origin_control()
    workstream = workstream_control()
    prefix = prefix_control()
    checks = {
        'copied_votes_do_not_amplify': all(r['pooled']['scores']['candidate-A'] == .8 for r in copies),
        'conflict_abstains_despite_majority': all(r['pooled']['reason'] == 'conflicting_labels' for r in copies),
        'new_origin_adds_score': new_origin['scores']['candidate-A'] == 1.6,
        'disagreement_retains_affinity': len(workstream['projection']['adjacency']) == 2,
        'workstream_does_not_transfer_role': workstream['proposal_class']['reason'] == 'no_support',
        'missing_result_abstains': prefix['before_receipt']['reason'] == 'no_support',
        'late_receipt_is_used_only_when_visible': prefix['after_receipt']['prediction'] == 'observed-failure',
        'future_evidence_does_not_change_prefix': prefix['earlier_export_unchanged'],
    }
    return {
        'evidence_status': 'Synthetic hand-specified controls; not semantic validation or a Google backend benchmark.',
        'scores_note': 'Scores are not probabilities. Declared distinct origins are not proof of independence.',
        'copy_controls': copies, 'new_origin_control': new_origin,
        'workstream_control': workstream, 'prefix_control': prefix, 'checks': checks,
    }


if __name__ == '__main__':
    result = demo()
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    if not all(result['checks'].values()):
        raise SystemExit('A synthetic graph control failed')
