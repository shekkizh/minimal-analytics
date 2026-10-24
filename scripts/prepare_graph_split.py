#!/usr/bin/env python3
"""Freeze an input-only, task-grouped split of a downloaded Who&When corpus.

Only question IDs, question text, history inputs and source provenance affect the
split. Raw files also contain annotations, but no annotation field is accessed or
copied. The optional label-export step opens gold only after the split is frozen.
Group exact task IDs OR
NFKC/casefold/whitespace-normalized questions across both source systems, preventing
same-task variants from entering different splits. This is not a task-family split.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import unicodedata


VERSION = 1
DEFAULT_SEED = 20261024


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def normalized_question(question):
    if not isinstance(question, str) or not question.strip():
        raise ValueError('Question must be a nonempty string')
    return ' '.join(unicodedata.normalize('NFKC', question).casefold().split())


def build_split(dataset, seed=DEFAULT_SEED):
    """Validate source bytes and normalized inputs, returning a label-free manifest.

    Groups are sorted by SHA256(f'{seed}:{group_id}'), with group_id as a tie-break.
    The first floor(3*N/5) groups train; next floor(N/5) validate; the rest test.
    Group IDs hash sorted task IDs and normalized-question hashes, not trace order.
    The manifest includes all group memberships and candidate counts, never labels.
    """
    if type(seed) is not int or seed < 0:
        raise ValueError('Seed must be a nonnegative integer')
    root = Path(dataset).resolve()
    provenance_bytes = (root / 'provenance.json').read_bytes()
    provenance = json.loads(provenance_bytes)
    logs_bytes = (root / 'logs.jsonl').read_bytes()
    if _sha(logs_bytes) != provenance['logs_sha256']:
        raise ValueError('Normalized corpus hash mismatch')
    events = {}
    for line in logs_bytes.decode('utf-8').splitlines():
        event = json.loads(line)
        if event['event_id'] in events:
            raise ValueError('Duplicate normalized event ID')
        events[event['event_id']] = event
    records = {}
    expected_events = {}
    for source in provenance['sources']:
        trace_id = source['trace_id']
        if trace_id in records:
            raise ValueError('Duplicate source trace ID')
        relative = Path(source['raw_path'])
        raw_path = (root / relative).resolve()
        if relative.is_absolute() or '..' in relative.parts or not raw_path.is_relative_to(root):
            raise ValueError('Source raw_path escapes dataset')
        raw = raw_path.read_bytes()
        blob_sha = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        if (len(raw) != source['bytes'] or _sha(raw) != source['sha256']
                or blob_sha != source['git_blob_sha1']):
            raise ValueError('Raw source hash or size mismatch')
        if source['revision'] != provenance['revision']:
            raise ValueError('Source revision mismatch')
        document = json.loads(raw)
        task_id = document['question_ID']
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError('question_ID must be a nonempty string')
        question = document['question']
        question_hash = _sha(normalized_question(question).encode())
        history = document['history']
        if not isinstance(history, list) or not history:
            raise ValueError('History must be a nonempty list')
        if len(relative.parts) != 3 or relative.parts[0] != 'raw' or relative.parts[1] not in {'Algorithm-Generated', 'Hand-Crafted'}:
            raise ValueError('Unexpected Who&When source-system path')
        for i, row in enumerate(history):
            if not isinstance(row, dict) or not isinstance(row.get('content'), str):
                raise ValueError('History content must be a string')
            role = row.get('role')
            actor = row.get('name') or role
            if not isinstance(role, str) or not role or not isinstance(actor, str) or not actor:
                raise ValueError('History role and actor must be nonempty strings')
            event_id = f'{trace_id}:step:{i}'
            expected_events[event_id] = dict(event_id=event_id, trace_id=trace_id,
                                             agent_id=actor, role=role, text=row['content'])
        inserted_question = not any(row['content'].strip() == question.strip() for row in history)
        if inserted_question:
            event_id = f'{trace_id}:question'
            expected_events[event_id] = dict(event_id=event_id, trace_id=trace_id,
                                             agent_id='user', role='user', text=question)
        records[trace_id] = {'task_id': task_id, 'question_hash': question_hash,
                             'source_system': relative.parts[1], 'candidate_nodes': len(history),
                             'normalized_events': len(history) + int(inserted_question),
                             'source_sha256': source['sha256'], 'source_git_blob_sha1': blob_sha}
    if events != expected_events:
        raise ValueError('Normalized inputs do not exactly match source histories and question policy')
    if len(records) != provenance['traces'] or len(events) != provenance['events']:
        raise ValueError('Provenance counts do not match source inputs')

    parent = {trace: trace for trace in records}

    def find(trace):
        while parent[trace] != trace:
            parent[trace] = parent[parent[trace]]
            trace = parent[trace]
        return trace

    def union(left, right):
        a, b = sorted((find(left), find(right)))
        parent[b] = a

    task_owner, question_owner = {}, {}
    for trace_id, record in sorted(records.items()):
        for value, owners in ((record['task_id'], task_owner), (record['question_hash'], question_owner)):
            if value in owners:
                union(trace_id, owners[value])
            else:
                owners[value] = trace_id
    components = defaultdict(list)
    for trace_id in records:
        components[find(trace_id)].append(trace_id)
    groups = []
    for traces in components.values():
        task_ids = sorted({records[t]['task_id'] for t in traces})
        question_hashes = sorted({records[t]['question_hash'] for t in traces})
        identity = {'question_ids': task_ids, 'question_hashes': question_hashes}
        group_id = 'task-' + _sha(_canonical(identity).encode())
        groups.append({'group_id': group_id, **identity, 'trace_ids': sorted(traces),
                       'source_systems': sorted({records[t]['source_system'] for t in traces})})
    groups.sort(key=lambda group: (_sha(f"{seed}:{group['group_id']}".encode()), group['group_id']))
    train_end, validation_end = len(groups) * 3 // 5, len(groups) * 3 // 5 + len(groups) // 5
    assignments, counts = {}, {split: Counter() for split in ('train', 'validation', 'test')}
    for i, group in enumerate(groups):
        split = 'train' if i < train_end else 'validation' if i < validation_end else 'test'
        group['split'] = split
        counts[split]['groups'] += 1
        for trace_id in group['trace_ids']:
            record = records[trace_id]
            assignments[trace_id] = {key: record[key] for key in ('source_system', 'candidate_nodes', 'normalized_events', 'source_sha256', 'source_git_blob_sha1')}
            assignments[trace_id].update(group_id=group['group_id'], split=split)
            counts[split]['traces'] += 1
            counts[split]['candidate_nodes'] += record['candidate_nodes']
            counts[split]['normalized_events'] += record['normalized_events']
    return {'schema_version': VERSION, 'dataset': 'Who&When', 'seed': seed,
            'source_revision': provenance['revision'], 'source_logs_sha256': provenance['logs_sha256'],
            'source_provenance_sha256': _sha(provenance_bytes),
            'grouping': {'rule': 'Union exact question_ID OR normalized-question equality across both source systems.',
                         'normalization': 'Unicode NFKC, casefold, split whitespace, join with one space.',
                         'task_id_namespace': 'Pinned Who&When question_ID shared across source systems.',
                         'group_id': 'task- + SHA256(canonical JSON of sorted unique question_ids and question_hashes).',
                         'limitation': 'Exact task grouping, not semantic near-duplicate or task-family isolation.'},
            'split_policy': {'order': "SHA256(f'{seed}:{group_id}'), then group_id",
                             'train_groups': 'floor(3*N/5)', 'validation_groups': 'floor(N/5)',
                             'test_groups': 'remainder', 'uses_target_labels': False},
            'candidate_policy': 'Original zero-based :step: history events only; added :question events excluded.',
            'groups': sorted(groups, key=lambda group: group['group_id']),
            'traces': dict(sorted(assignments.items())),
            'counts': {split: {key: counts[split][key] for key in ('groups', 'traces', 'candidate_nodes', 'normalized_events')}
                       for split in ('train', 'validation', 'test')}}


def split_labels(dataset, manifest, output):
    """Export gold cases to fresh, separate split files; never change the split.

    This explicit evaluation-only operation opens gold.json. Feature construction
    and split preparation do not need its outputs. The label receipt pins source
    labels and each output by SHA256; test labels are for the final locked scorer.
    """
    if manifest != build_split(dataset, seed=manifest['seed']):
        raise ValueError('Split manifest does not match the current source inputs')
    root, output = Path(dataset), Path(output)
    gold_bytes = (root / 'gold.json').read_bytes()
    cases = json.loads(gold_bytes)['cases']
    grouped = {split: [] for split in ('train', 'validation', 'test')}
    seen = set()
    for case in cases:
        trace_id = case['trace_id']
        if trace_id not in manifest['traces'] or trace_id in seen:
            raise ValueError('Gold has an unknown or duplicate trace')
        seen.add(trace_id)
        record = manifest['traces'][trace_id]
        expected = case['expected']
        if (not isinstance(expected, list) or len(expected) != 1
                or not isinstance(expected[0], dict) or expected[0].get('kind') != 'failure'):
            raise ValueError('Expected one designated-step reference per trace')
        ids = expected[0].get('evidence_event_ids')
        candidates = {f'{trace_id}:step:{i}' for i in range(record['candidate_nodes'])}
        if not isinstance(ids, list) or len(ids) != 1 or not isinstance(ids[0], str) or ids[0] not in candidates:
            raise ValueError('Gold target is not a candidate history step in its trace')
        grouped[record['split']].append(case)
    if seen != set(manifest['traces']):
        raise ValueError('Gold does not cover every split trace')
    rendered = {split: (json.dumps({'cases': sorted(rows, key=lambda row: row['trace_id'])},
                                  ensure_ascii=False, indent=2) + '\n').encode()
                for split, rows in grouped.items()}
    receipt = {'source_gold_sha256': _sha(gold_bytes),
               'split_definition_sha256': _sha(_canonical(manifest).encode()),
               'note': 'Evaluation labels only. Open test.json only for the final locked comparison.',
               'files': {split: {'path': f'{split}.json', 'cases': len(grouped[split]),
                                 'sha256': _sha(contents)} for split, contents in rendered.items()}}
    output.mkdir(parents=True, exist_ok=False)
    for split, contents in rendered.items():
        with (output / f'{split}.json').open('xb') as stream:
            stream.write(contents)
    with (output / 'manifest.json').open('x', encoding='utf-8') as stream:
        json.dump(receipt, stream, indent=2)
        stream.write('\n')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--seed', type=int, default=DEFAULT_SEED)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--labels-output', type=Path, help='Explicitly export evaluation labels into this fresh directory')
    args = parser.parse_args()
    manifest = build_split(args.dataset, args.seed)
    output = args.output or args.dataset / 'splits.json'
    # A later explicit label export may reuse, but cannot modify, a frozen split.
    if output.exists() and args.labels_output is not None:
        if json.loads(output.read_text()) != manifest:
            raise ValueError('Existing split differs; refusing to change the frozen split')
    else:
        with output.open('x', encoding='utf-8') as stream:
            json.dump(manifest, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    result = {'output': str(output), 'manifest_sha256': _sha(output.read_bytes()),
              'counts': manifest['counts']}
    if args.labels_output is not None:
        result['label_export'] = split_labels(args.dataset, manifest, args.labels_output)
        result['labels_output'] = str(args.labels_output)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
