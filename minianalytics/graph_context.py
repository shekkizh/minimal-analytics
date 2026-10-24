"""Retrospective context views over one recorded trace, without dependencies.

Recorded order is not causality or message exposure. Exact agent_id equality is
an envelope identity match, not authentication. Lexical and cluster context are
hypotheses, not verified semantic relations. Exact-text deduplication is a context
cap, not evidence of common origin. This helper makes no prospective-cutoff claim.
"""
import hashlib
import math
import re


KINDS = ('previous_event', 'next_event', 'previous_actor', 'next_actor',
         'lexical', 'cluster', 'flattened')


def _name(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{field} must be a nonempty string')


def build_context(events, similarities, assignments=None, deduplicate=False):
    """Return channels[target] neighbor rows, an uncapped edge ledger, and stats.

    Events are envelope dictionaries in recorded history order. Similarities are
    unique (i, j, positive finite weight) triples with 0 <= i < j < n. Assignments
    are optional integer/string cluster IDs; None means unassigned. Cluster rows
    average over every other event in the same supplied cluster. Flattened rows
    union order, actor and lexical context, taking maximum duplicate-edge weight.

    Every nonempty row sums to one. When deduplicate=True, retain one neighbor per
    exact UTF-8 text SHA256, choosing highest raw weight then lowest source index,
    before normalization. Neither self-neighbors nor target text enter this cap.
    The original edge ledger retains both lexical directions and all occurrences;
    cluster assignments only define context and are not asserted source edges.
    """
    if type(deduplicate) is not bool:
        raise ValueError('deduplicate must be boolean')
    events = list(events)
    n = len(events)
    identifiers, traces = set(), set()
    for event in events:
        if not isinstance(event, dict):
            raise ValueError('Events must be envelope dictionaries')
        for field in ('event_id', 'trace_id', 'agent_id'):
            _name(event.get(field), field)
        if not isinstance(event.get('text'), str):
            raise ValueError('Event text must be a string')
        if event['event_id'] in identifiers:
            raise ValueError('Duplicate event_id')
        identifiers.add(event['event_id'])
        traces.add(event['trace_id'])
    if len(traces) > 1:
        raise ValueError('Cross-trace context is not allowed')
    clusters = {}
    if assignments is not None:
        assignments = list(assignments)
        if len(assignments) != n:
            raise ValueError('assignments must have one entry per event')
        for i, cluster in enumerate(assignments):
            if cluster is None:
                continue
            if type(cluster) not in (int, str) or (isinstance(cluster, str) and not cluster.strip()):
                raise ValueError('Cluster IDs must be integers, nonempty strings, or None')
            clusters.setdefault(cluster, []).append(i)
    channels = {kind: [{} for _ in events] for kind in KINDS}
    edges = []

    def edge(source, target, kind, weight, status):
        evidence = {'source_index': source, 'target_index': target,
                    'source_event_id': events[source]['event_id'],
                    'target_event_id': events[target]['event_id']}
        edges.append({'source': source, 'target': target, 'kind': kind,
                      'weight': weight, 'status': status, **evidence, 'evidence': evidence})

    def ordered(source, target, suffix, kind):
        channels[f'previous_{suffix}'][target][source] = 1.0
        channels[f'next_{suffix}'][source][target] = 1.0
        edge(source, target, kind, 1.0, 'observed')

    previous_actor = {}
    for i, event in enumerate(events):
        if i:
            ordered(i - 1, i, 'event', 'recorded_next')
        actor = event['agent_id']
        if actor in previous_actor:
            ordered(previous_actor[actor], i, 'actor', 'same_actor_next')
        previous_actor[actor] = i
    seen = set()
    for row in similarities:
        if not isinstance(row, (tuple, list)) or len(row) != 3:
            raise ValueError('Similarities must be (i, j, weight) triples')
        i, j, weight = row
        if type(i) is not int or type(j) is not int or not 0 <= i < j < n:
            raise ValueError('Similarity endpoints must be integers with 0 <= i < j < n')
        try:
            valid = type(weight) in (int, float) and math.isfinite(weight) and weight > 0
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError('Similarity weight must be positive and finite')
        if (i, j) in seen:
            raise ValueError('Duplicate similarity pair')
        seen.add((i, j))
        for source, target in ((i, j), (j, i)):
            channels['lexical'][target][source] = weight
            edge(source, target, 'similar', weight, 'hypothesis')
    for members in clusters.values():
        for target in members:
            channels['cluster'][target] = {source: 1.0 for source in members if source != target}
    for kind in KINDS[:5]:
        for target, row in enumerate(channels[kind]):
            for source, weight in row.items():
                combined = channels['flattened'][target]
                combined[source] = max(combined.get(source, 0), weight)
    text_hashes = [hashlib.sha256(event['text'].encode('utf-8')).hexdigest() for event in events]
    stats = {'nodes': n, 'edges': len(edges), 'trace_id': next(iter(traces), None),
             'analysis_mode': 'retrospective_complete_trace', 'deduplicate': deduplicate,
             'deduplication_scope': 'Exact text context cap; not verified common origin.',
             'channels': {}}
    output = {}
    for kind, rows in channels.items():
        candidates, retained, normalized = sum(map(len, rows)), 0, []
        for row in rows:
            if deduplicate:
                winners = {}
                for source, weight in sorted(row.items(), key=lambda item: (-item[1], item[0])):
                    winners.setdefault(text_hashes[source], (source, weight))
                row = dict(winners.values())
            retained += len(row)
            # Scale before summing, so even many large finite weights normalize.
            maximum = max(row.values(), default=1.0)
            total = math.fsum(weight / maximum for weight in row.values())
            normalized.append([[source, (weight / maximum) / total]
                               for source, weight in sorted(row.items())])
        output[kind] = normalized
        stats['channels'][kind] = {'candidate_neighbors': candidates, 'retained_neighbors': retained,
                                   'removed_repeated_text': candidates - retained,
                                   'isolate_indices': [i for i, row in enumerate(normalized) if not row]}
    return {'channels': output, 'edges': sorted(edges, key=lambda row: (row['kind'], row['source'], row['target'])),
            'stats': stats}


def _who_when_role(raw):
    """Interpret only the inspected Who&When Orchestrator display convention."""
    if raw in ('Orchestrator (thought)', 'Orchestrator (termination condition)'):
        return 'Orchestrator', None
    match = re.fullmatch(r'Orchestrator \(-> ([^()\r\n]+)\)', raw)
    if match and match[1].strip() and match[1] == match[1].strip():
        return 'Orchestrator', match[1]
    return raw, None


def build_routed_context(events):
    """Source-specific recorded-role context; no free-text route extraction.

    Normalize only Who&When's known Orchestrator thought, termination-condition
    and addressed display roles. Other actor strings retain exact identity. A
    routed message is matched to the next event with its named canonical actor.
    A newer request to the same recipient abandons the older pending request;
    only the latest remains eligible. This is an addressed-role matching hint,
    never evidence of delivery, exposure, causation or authenticated identity.

    addressed_request[response] points to the request; addressed_response[request]
    points to its matched later event. All nonempty rows have one weight-one
    neighbor. The ledger is directed earlier to later and retains raw source
    roles. Analysis is retrospective over the complete supplied trace.
    """
    events = list(events)
    validated = build_context(events, [])
    roles = [_who_when_role(event['agent_id']) for event in events]
    names = ('previous_canonical_actor', 'next_canonical_actor',
             'addressed_request', 'addressed_response')
    channels = {name: [[] for _ in events] for name in names}
    edges, overwritten = [], []
    previous, pending = {}, {}

    def link(source, target, kind, status):
        evidence = {'source_index': source, 'target_index': target,
                    'source_event_id': events[source]['event_id'],
                    'target_event_id': events[target]['event_id'],
                    'source_raw_role': events[source]['agent_id'],
                    'target_raw_role': events[target]['agent_id']}
        edges.append({'source': source, 'target': target, 'kind': kind,
                      'weight': 1.0, 'status': status, **evidence, 'evidence': evidence})

    for i, (actor, recipient) in enumerate(roles):
        if actor in previous:
            source = previous[actor]
            channels['previous_canonical_actor'][i] = [[source, 1.0]]
            channels['next_canonical_actor'][source] = [[i, 1.0]]
            link(source, i, 'canonical_actor_next', 'observed')
        previous[actor] = i
        # Handle replacement before matching, including routes to Orchestrator.
        if recipient is not None and recipient in pending:
            overwritten.append(pending.pop(recipient))
        if actor in pending:
            source = pending.pop(actor)
            channels['addressed_request'][i] = [[source, 1.0]]
            channels['addressed_response'][source] = [[i, 1.0]]
            link(source, i, 'addressed_role_match', 'hypothesis')
        if recipient is not None:
            pending[recipient] = i
    stats = {'nodes': len(events), 'edges': len(edges),
             'trace_id': validated['stats']['trace_id'],
             'analysis_mode': 'retrospective_complete_trace',
             'route_semantics': 'Addressed-role matching hint; not delivery or exposure proof.',
             'canonical_actor_ids': [actor for actor, _ in roles],
             'normalized_roles': sum(actor != event['agent_id'] for event, (actor, _) in zip(events, roles)),
             'routed_messages': sum(recipient is not None for _, recipient in roles),
             'matched_routes': sum(edge['kind'] == 'addressed_role_match' for edge in edges),
             'overwritten_request_indices': sorted(overwritten),
             'unmatched_request_indices': sorted(pending.values()),
             'channels': {name: {'retained_neighbors': sum(map(len, rows)),
                                  'isolate_indices': [i for i, row in enumerate(rows) if not row]}
                          for name, rows in channels.items()}}
    return {'channels': channels,
            'edges': sorted(edges, key=lambda row: (row['kind'], row['source'], row['target'])),
            'stats': stats}
