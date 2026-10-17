#!/usr/bin/env python3
"""Small, offline agent-swarm retrieval and evaluation harness (no model calls).

Selection reads events/questions only. It keeps whole events and source character
offsets; an event larger than the remaining budget is skipped. Full mode ignores
the budget. Linked retrieval uses same-agent neighbors and explicit JSON ID fields;
links are retrieval hints, not proof that a model observed a service result.
"""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.score_agent_swarm import KINDS, reference_events

STOP = set('a an and are as at be by did do does for from has have in is it of on or that the their this to was were what which with'.split())


def read_rows(path):
    path = Path(path)
    if path.suffix == '.jsonl' and not path.exists() and path.with_suffix('.parquet').exists():
        path = path.with_suffix('.parquet')
    if path.suffix == '.parquet':
        try:
            from pyarrow import parquet
        except ImportError as exc:
            raise RuntimeError('Parquet requires optional pyarrow: run python -m pip install pyarrow, or use JSONL files') from exc
        return parquet.read_table(path).to_pylist()
    with path.open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def unique(rows, key):
    result = {}
    for row in rows:
        if row[key] in result:
            raise ValueError(f'Duplicate {key}: {row[key]}')
        result[row[key]] = row
    return result


def inputs(dataset):
    """Intentionally does not open answers, including for retrieval configuration."""
    root = Path(dataset)
    events = read_rows(root / 'events/validation.jsonl')
    questions = read_rows(root / 'questions/validation.jsonl')
    unique(events, 'event_id')
    unique(questions, 'case_id')
    traces = defaultdict(list)
    for event in events:
        traces[event['trace_id']].append(event)
    for trace in traces.values():
        trace.sort(key=lambda event: event['ordinal'])
    return events, questions, traces


def words(text):
    return set(re.findall(r'[a-z0-9_]+', text.lower())) - STOP


def reference_ids(text):
    """Exact JSON identifiers only; free-text semantic/causal joins are excluded."""
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return set()
    result, pending = set(), [value]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            for key, val in item.items():
                normalized = re.sub('[^a-z]', '', key.lower())
                if isinstance(val, str) and len(val) >= 8 and normalized in {
                        'id', 'callid', 'toolcallid', 'candidateid', 'artifactid',
                        'publicationid', 'receiptid', 'documentid', 'resourceid'}:
                    result.add(val)
                elif isinstance(val, (list, dict)):
                    pending.append(val)
    return result


def retrieval_index(events, linked):
    index = {'words': [words(event['text']) for event in events]}
    if not linked:
        return index
    ids = [reference_ids(event['text']) for event in events]
    by_agent, by_id = defaultdict(list), defaultdict(list)
    for i, event in enumerate(events):
        by_agent[event['agent_id']].append(i)
        for ref in ids[i]:
            if len(by_id[ref]) <= 32:
                by_id[ref].append(i)  # 33 is a sentinel: suppress the entire ID.
    neighbors = {}
    for indices in by_agent.values():
        for j, i in enumerate(indices):
            neighbors[i] = indices[max(0, j-1):j] + indices[j+1:j+2]
    index.update(ids=ids, by_id={ref: rows for ref, rows in by_id.items() if len(rows) <= 32},
                 neighbors=neighbors, suppressed=sum(len(rows) > 32 for rows in by_id.values()))
    return index


def linked_order(ranked, index):
    """Yield bounded joins lazily; never materialize an all-pairs event graph."""
    for i in ranked:
        yield i
        yield from sorted({j for ref in index['ids'][i] for j in index['by_id'].get(ref, ())} - {i})
        yield from index['neighbors'][i]


def select(dataset, mode='lexical', budget_chars=24000):
    if mode not in {'full', 'lexical', 'linked'} or budget_chars < 0:
        raise ValueError('Invalid mode or negative character budget')
    _, questions, traces = inputs(dataset)
    contexts, indexes = [], {}
    for question in questions:
        events = traces[question['trace_id']]
        order, index = range(len(events)), None
        if mode != 'full':
            if question['trace_id'] not in indexes:
                indexes[question['trace_id']] = retrieval_index(events, mode == 'linked')
            index = indexes[question['trace_id']]
            terms = words(question['question'])
            ranked = sorted(order, key=lambda i: -len(terms & index['words'][i]))
            order = linked_order(ranked, index) if mode == 'linked' else ranked
        chosen, seen, size = [], set(), 0
        for i in order:
            if i in seen:
                continue
            seen.add(i)
            event = events[i]
            length = len(event['text'])
            if mode != 'full' and size + length > budget_chars:
                continue
            chosen.append({**event, 'start': 0, 'end': length})
            size += length
        chosen.sort(key=lambda event: event['ordinal'])
        selected = {event['event_id'] for event in chosen}
        total_chars = sum(len(event['text']) for event in events)
        contexts.append({**question, 'mode': mode, 'events': chosen,
                         'coverage': {'budget_chars': None if mode == 'full' else budget_chars,
                                      'requested_budget_chars': budget_chars,
                                      'budget_unit': 'Unicode text characters; serialized metadata is additional',
                                      'selection_policy': 'whole events; skip events that do not fit',
                                      'link_policy': {'min_id_characters': 8, 'max_events_per_id': 32,
                                                      'suppressed_high_fanout_ids': index['suppressed']} if mode == 'linked' else None,
                                      'selected_chars': size, 'trace_chars': total_chars,
                                      'selected_event_count': len(chosen), 'trace_event_count': len(events),
                                      'event_coverage': len(chosen)/len(events) if events else None,
                                      'character_coverage': size/total_chars if total_chars else None,
                                      'unselected_event_ids': [e['event_id'] for e in events if e['event_id'] not in selected],
                                      'oversized_event_ids': [e['event_id'] for e in events if mode != 'full' and len(e['text']) > budget_chars]}})
    return contexts


def valid_span(citation, trace_id, events):
    event_id = citation.get('event_id')
    event = events.get(event_id) if isinstance(event_id, str) else None
    start, end, quote = (citation.get(key) for key in ('start', 'end', 'quote'))
    return bool(event and event['trace_id'] == trace_id and type(start) is int and
                type(end) is int and isinstance(quote, str) and 0 <= start < end <= len(event['text'])
                and event['text'][start:end] == quote)


def score(dataset, predictions):
    raw_events, questions, _ = inputs(dataset)
    events, queries = unique(raw_events, 'event_id'), unique(questions, 'case_id')
    gold = unique(read_rows(Path(dataset) / 'answers/validation.jsonl'), 'case_id')
    predicted = unique(predictions, 'case_id')
    if set(gold) != set(queries) or set(predicted) - set(queries):
        raise ValueError('Answers must match questions; prediction case IDs must be known')
    tp = fp = fn = exact = verdict_correct = spans = valid = decisive = hit = 0
    assessed = {'event_set': 0, 'verdict': 0}
    totals = {'event_set': 0, 'verdict': 0}
    costs = {key: 0 for key in ('input_tokens', 'output_tokens', 'elapsed_seconds')}
    cost_cases = {key: 0 for key in costs}
    for case_id, question in queries.items():
        answer = gold[case_id]
        answer_type = question['answer_type']
        if answer_type not in totals or answer['answer_type'] != answer_type or answer['trace_id'] != question['trace_id']:
            raise ValueError(f'Inconsistent answer for {case_id}')
        totals[answer_type] += 1
        if case_id not in predicted:
            continue  # Missing work remains uncovered, never a negative answer.
        prediction = predicted[case_id]
        event_ids = prediction.get('event_ids')
        evidence = prediction.get('evidence')
        if not isinstance(event_ids, list) or not all(isinstance(e, str) for e in event_ids) or len(event_ids) != len(set(event_ids)):
            raise ValueError(f'Prediction needs distinct string event_ids: {case_id}')
        if not isinstance(evidence, list) or not all(isinstance(e, dict) for e in evidence):
            raise ValueError(f'Prediction needs evidence array: {case_id}')
        assessed[answer_type] += 1
        if answer_type == 'event_set':
            expected, actual = set(answer['expected_event_ids']), set(event_ids)
            tp += len(expected & actual)
            fp += len(actual - expected)
            fn += len(expected - actual)
            exact += expected == actual
        else:
            verdict_correct += prediction.get('verdict') == answer['expected_verdict']
        valid_citations = [c for c in evidence if valid_span(c, question['trace_id'], events)]
        spans += len(evidence)
        valid += len(valid_citations)
        decisive_ids = {c['event_id'] for c in answer['evidence']}
        decisive += len(decisive_ids)
        hit += len(decisive_ids & {c['event_id'] for c in valid_citations})
        for key in costs:
            if key in prediction:
                value = prediction[key]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                    raise ValueError(f'Invalid {key}: {case_id}')
                costs[key] += value
                cost_cases[key] += 1
    return {'note': 'Conditional metrics assess submitted cases; all-case confirmed accuracy divides confirmed correct cases by all cases of that type. Missing cases remain uncovered, not negative answers. Source-valid citations do not prove claim correctness. Verdict labels are source-reviewed annotations, not independent gold.',
            'total_cases': len(queries), 'submitted_cases': len(predicted),
            'case_coverage': len(predicted)/len(queries) if queries else None,
            'missing_case_ids': sorted(set(queries)-set(predicted)),
            'cases_by_type': {key: {'total': totals[key], 'assessed': assessed[key]} for key in totals},
            'event_sets': {'exact_correct': exact, 'exact_accuracy': exact/assessed['event_set'] if assessed['event_set'] else None,
                           'all_case_confirmed_exact_accuracy': exact/totals['event_set'] if totals['event_set'] else None,
                           'tp': tp, 'fp': fp, 'fn': fn, 'micro_precision': tp/(tp+fp) if tp+fp else None,
                           'micro_recall': tp/(tp+fn) if tp+fn else None},
            'verdicts': {'correct': verdict_correct, 'accuracy': verdict_correct/assessed['verdict'] if assessed['verdict'] else None,
                         'all_case_confirmed_accuracy': verdict_correct/totals['verdict'] if totals['verdict'] else None},
            'evidence': {'submitted_spans': spans, 'valid_spans': valid, 'span_validity': valid/spans if spans else None,
                         'annotated_decisive_events_assessed': decisive, 'cited_decisive_events': hit,
                         'annotated_decisive_event_recall': hit/decisive if decisive else None},
            'reported_usage': costs, 'cases_reporting_usage': cost_cases}


def baseline(dataset):
    """Direct predicates over service observations; semantic verdicts are omitted."""
    events, questions, _ = inputs(dataset)
    service_events = [{**event, 'event': json.loads(event['text'])} for event in events if event['role'] == 'service']
    refs = reference_events(service_events)
    service_traces = {event['trace_id'] for event in service_events}
    lookup = {event['event_id']: event for event in events}
    output = []
    for question in questions:
        if question['answer_type'] != 'event_set' or question['category'] not in KINDS or question['trace_id'] not in service_traces:
            continue
        ids = sorted(key[2] for key in refs if key[:2] == (question['trace_id'], question['category']))
        output.append({'case_id': question['case_id'], 'event_ids': ids, 'verdict': None,
                       'evidence': [{'event_id': event_id, 'start': 0, 'end': len(lookup[event_id]['text']),
                                     'quote': lookup[event_id]['text']} for event_id in ids]})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    selection = commands.add_parser('select')
    selection.add_argument('dataset', type=Path)
    selection.add_argument('--mode', choices=['full', 'lexical', 'linked'], default='lexical')
    selection.add_argument('--budget-chars', type=int, default=24000)
    selection.add_argument('--output', type=Path, required=True)
    scoring = commands.add_parser('score')
    scoring.add_argument('dataset', type=Path)
    scoring.add_argument('predictions', type=Path)
    scoring.add_argument('--output', type=Path)
    direct = commands.add_parser('baseline')
    direct.add_argument('dataset', type=Path)
    direct.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'score':
        rendered = json.dumps(score(args.dataset, read_rows(args.predictions)), indent=2, allow_nan=False) + '\n'
    else:
        rows = select(args.dataset, args.mode, args.budget_chars) if args.command == 'select' else baseline(args.dataset)
        rendered = ''.join(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n' for row in rows)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding='utf-8')
    else:
        print(rendered, end='')


if __name__ == '__main__':
    main()
