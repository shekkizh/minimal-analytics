import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.prepare_graph_split import build_split, split_labels


class GraphSplitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.docs = [
            ('a', 'Algorithm-Generated', 'task-a', 'Alpha question'),
            ('b', 'Hand-Crafted', 'task-a', 'Beta question'),
            ('c', 'Algorithm-Generated', 'task-c', '  ＢＥＴＡ   QUESTION  '),
        ] + [(f's{i}', 'Algorithm-Generated', f'task-{i}', f'Question {i}') for i in range(10)]
        self.write_dataset()

    @staticmethod
    def sha(data):
        return hashlib.sha256(data).hexdigest()

    def write_dataset(self, annotation='DO_NOT_COPY_TARGET_LABEL', reverse=False):
        sources, events = [], []
        rows = list(reversed(self.docs)) if reverse else self.docs
        for trace, system, task, question in rows:
            history = [{'role': 'assistant', 'name': 'worker', 'content': 'Original source.'},
                       {'role': 'user', 'name': 'peer', 'content': 'A second source.'}]
            document = dict(question_ID=task, question=question, history=history,
                            mistake_agent=annotation, mistake_step=annotation,
                            mistake_reason=annotation, ground_truth=annotation)
            raw = json.dumps(document, ensure_ascii=False).encode()
            relative = Path('raw') / system / f'{trace}.json'
            (self.root / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.root / relative).write_bytes(raw)
            sources.append(dict(trace_id=trace, raw_path=str(relative), revision='immutable-source',
                                bytes=len(raw), sha256=self.sha(raw),
                                git_blob_sha1=hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()))
            events.append(dict(event_id=f'{trace}:question', trace_id=trace, agent_id='user', role='user', text=question))
            for i, row in enumerate(history):
                events.append(dict(event_id=f'{trace}:step:{i}', trace_id=trace,
                                   agent_id=row['name'], role=row['role'], text=row['content']))
        logs = ''.join(json.dumps(event, ensure_ascii=False) + '\n' for event in events).encode()
        (self.root / 'logs.jsonl').write_bytes(logs)
        (self.root / 'provenance.json').write_text(json.dumps(dict(sources=sources, revision='immutable-source',
                                                    logs_sha256=self.sha(logs), traces=len(rows), events=len(events))))
        # Deliberately unusable labels: split preparation must never open these.
        (self.root / 'attribution.json').write_text('not JSON')
        (self.root / 'gold.json').write_text('not JSON')

    def test_union_is_transitive_across_systems_and_normalized_text(self):
        result = build_split(self.root)
        groups = {result['traces'][trace]['group_id'] for trace in ('a', 'b', 'c')}
        self.assertEqual(len(groups), 1)
        splits = {result['traces'][trace]['split'] for trace in ('a', 'b', 'c')}
        self.assertEqual(len(splits), 1)
        self.assertEqual(len(result['groups']), 11)
        self.assertEqual([result['counts'][split]['groups'] for split in ('train', 'validation', 'test')], [6, 2, 3])
        self.assertEqual(sum(v['candidate_nodes'] for v in result['counts'].values()), 26)
        self.assertEqual(sum(v['normalized_events'] for v in result['counts'].values()), 39)

    def test_annotation_values_do_not_influence_groups_or_assignments(self):
        original_open = Path.open

        def guarded(path, *args, **kwargs):
            if path.name in {'attribution.json', 'gold.json'}:
                raise AssertionError('Split accessed labels')
            return original_open(path, *args, **kwargs)

        with patch.object(Path, 'open', guarded):
            first = build_split(self.root)
        self.assertNotIn('DO_NOT_COPY_TARGET_LABEL', json.dumps(first))
        self.write_dataset(annotation={'invalid': ['different', 'labels']})
        second = build_split(self.root)
        self.assertEqual(first['groups'], second['groups'])
        self.assertEqual(first['counts'], second['counts'])
        self.assertEqual({t: r['split'] for t, r in first['traces'].items()},
                         {t: r['split'] for t, r in second['traces'].items()})
        self.assertNotEqual(first['source_provenance_sha256'], second['source_provenance_sha256'])

    def test_order_independence_and_seed_is_explicit(self):
        first = build_split(self.root)
        self.write_dataset(reverse=True)
        second = build_split(self.root)
        self.assertEqual(first['groups'], second['groups'])
        self.assertEqual(first['traces'], second['traces'])
        third = build_split(self.root, seed=1)
        self.assertNotEqual([(g['group_id'], g['split']) for g in first['groups']],
                            [(g['group_id'], g['split']) for g in third['groups']])
        for seed in (True, -1, 1.5):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                build_split(self.root, seed=seed)

    def test_source_or_corpus_tampering_is_rejected(self):
        raw = self.root / 'raw/Algorithm-Generated/a.json'
        raw.write_bytes(raw.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'Raw source'):
            build_split(self.root)
        self.write_dataset()
        logs = self.root / 'logs.jsonl'
        logs.write_bytes(logs.read_bytes() + b'\n')
        with self.assertRaisesRegex(ValueError, 'corpus hash'):
            build_split(self.root)

    def test_matching_corpus_hash_does_not_hide_wrong_step_mapping(self):
        logs = self.root / 'logs.jsonl'
        rows = [json.loads(line) for line in logs.read_text().splitlines()]
        rows[1]['event_id'] = 'a:step:99'
        contents = ''.join(json.dumps(row) + '\n' for row in rows).encode()
        logs.write_bytes(contents)
        path = self.root / 'provenance.json'
        provenance = json.loads(path.read_text())
        provenance['logs_sha256'] = self.sha(contents)
        path.write_text(json.dumps(provenance))
        with self.assertRaisesRegex(ValueError, 'exactly match'):
            build_split(self.root)

    def test_manifest_references_every_trace_once_and_no_question_nodes_as_candidates(self):
        result = build_split(self.root)
        traces = [trace for group in result['groups'] for trace in group['trace_ids']]
        self.assertEqual(len(traces), len(set(traces)))
        self.assertEqual(set(traces), set(result['traces']))
        for row in result['traces'].values():
            self.assertEqual(row['candidate_nodes'], 2)
            self.assertEqual(row['normalized_events'], 3)
        self.assertFalse(result['split_policy']['uses_target_labels'])


    def write_gold(self):
        cases = [{'trace_id': trace, 'pair_id': None, 'variant': 'original',
                  'expected': [{'kind': 'failure', 'evidence_event_ids': [f'{trace}:step:0']}]}
                 for trace, _, _, _ in self.docs]
        (self.root / 'gold.json').write_text(json.dumps({'cases': cases}))
        return cases

    def test_explicit_label_export_is_disjoint_complete_and_immutable(self):
        cases = self.write_gold()
        manifest = build_split(self.root)
        output = self.root / 'evaluation-labels'
        receipt = split_labels(self.root, manifest, output)
        all_cases = []
        for split in ('train', 'validation', 'test'):
            path = output / f'{split}.json'
            rows = json.loads(path.read_text())['cases']
            self.assertTrue(all(manifest['traces'][row['trace_id']]['split'] == split for row in rows))
            self.assertEqual(receipt['files'][split]['sha256'], self.sha(path.read_bytes()))
            self.assertEqual(receipt['files'][split]['cases'], len(rows))
            all_cases.extend(rows)
        self.assertEqual(sorted(all_cases, key=lambda row: row['trace_id']),
                         sorted(cases, key=lambda row: row['trace_id']))
        original = (output / 'test.json').read_bytes()
        with self.assertRaises(FileExistsError):
            split_labels(self.root, manifest, output)
        self.assertEqual((output / 'test.json').read_bytes(), original)

    def test_label_export_rejects_wrong_targets_and_changed_split_before_writing(self):
        cases = self.write_gold()
        manifest = build_split(self.root)
        cases[0]['expected'][0]['evidence_event_ids'] = ['b:step:0']
        (self.root / 'gold.json').write_text(json.dumps({'cases': cases}))
        output = self.root / 'evaluation-labels'
        with self.assertRaisesRegex(ValueError, 'candidate history step'):
            split_labels(self.root, manifest, output)
        self.assertFalse(output.exists())
        self.write_gold()
        manifest['traces']['a']['split'] = 'wrong'
        with self.assertRaisesRegex(ValueError, 'manifest does not match'):
            split_labels(self.root, manifest, output)
        self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
