"""Experiment boundary controls using synthetic inputs and stdlib-only stubs."""
from contextlib import ExitStack, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import evaluate_swarm_graph as experiment


class Matrix:
    def __init__(self, rows):
        self.rows = list(rows)
        self.shape = (len(self.rows), 1)

    def __getitem__(self, indices):
        return Matrix([self.rows[i] for i in indices])


class Vector(list):
    def tolist(self):
        return list(self)


class Probabilities:
    def __init__(self, size):
        self.values = [.8 if i % 2 == 0 else .2 for i in range(size)]

    def __getitem__(self, item):
        if item != (slice(None), 1):
            raise AssertionError('Unexpected model score extraction')
        return Vector(self.values)


class GraphExperimentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dataset = self.root / 'dataset'
        self.dataset.mkdir()
        self.labels = self.dataset / 'evaluation-labels'
        self.labels.mkdir()
        self.events = []
        records = {}
        files = {}
        for split, trace in [('train', 'tr'), ('validation', 'va'), ('test', 'te')]:
            records[trace] = {'split': split, 'group_id': 'group-' + trace, 'candidate_nodes': 2}
            self.events.append(dict(event_id=f'{trace}:question', trace_id=trace,
                                    agent_id='user', role='user', text='Original task question'))
            for i in range(2):
                self.events.append(dict(event_id=f'{trace}:step:{i}', trace_id=trace,
                                        agent_id='actor-' + trace, role='user' if i else 'assistant',
                                        text=f'{split}-only source marker {i}'))
            path = self.labels / f'{split}.json'
            path.write_text(json.dumps({'cases': [{'trace_id': trace, 'expected': [
                {'kind': 'failure', 'evidence_event_ids': [f'{trace}:step:0']}]}]}))
            files[split] = {'path': f'{split}.json', 'cases': 1, 'sha256': experiment.digest(path)}
        logs = self.dataset / 'logs.jsonl'
        logs.write_text(''.join(json.dumps(row) + '\n' for row in self.events))
        self.splits = self.dataset / 'splits.json'
        self.splits.write_text(json.dumps({'source_logs_sha256': experiment.digest(logs), 'traces': records}))
        (self.labels / 'manifest.json').write_text(json.dumps({'files': files,
            'source_gold_sha256': 'synthetic-source',
            'split_definition_sha256': hashlib.sha256(json.dumps(json.loads(self.splits.read_text()),
                sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()}))
        self.backend = self.root / 'native-backend'
        self.backend.write_text('synthetic backend identity')
        self.calls = {'text_fit': [], 'dict_fit': [], 'model_fit': [], 'model_options': [], 'sample_weights': [], 'contexts': [], 'bundle': None}

    def args(self, output='development', frozen=None):
        return SimpleNamespace(dataset=self.dataset, splits=self.splits, backend=self.backend,
                               output=self.root / output, frozen=frozen)

    def stub_dependencies(self):
        calls = self.calls

        class TextVectorizer:
            def __init__(self, **kwargs):
                pass

            def fit(self, rows):
                calls['text_fit'].append(list(rows))
                return self

            def transform(self, rows):
                return Matrix(rows)

        class DictVectorizer(TextVectorizer):
            def fit(self, rows):
                calls['dict_fit'].append(list(rows))
                return self

        class LogisticRegression:
            def __init__(self, **kwargs):
                self.n_iter_ = Vector([1])
                calls['model_options'].append(kwargs)

            def fit(self, rows, labels, sample_weight=None):
                calls['model_fit'].append((rows.rows, list(labels)))
                calls['sample_weights'].append(sample_weight)
                return self

            def predict_proba(self, rows):
                return Probabilities(rows.shape[0])

        def dump_bundle(bundle, path):
            calls['bundle'] = bundle
            Path(path).write_bytes(b'synthetic fitted model bytes')

        def contexts(traces, vectors, binary, directory):
            calls['contexts'].append((list(traces), vectors.rows))
            return {}, []

        modules = {name: ModuleType(name) for name in ('joblib', 'sklearn',
            'sklearn.feature_extraction', 'sklearn.feature_extraction.text',
            'sklearn.linear_model', 'sklearn.exceptions')}
        modules['joblib'].dump = dump_bundle
        modules['joblib'].load = lambda path: calls['bundle']
        modules['sklearn.feature_extraction.text'].TfidfVectorizer = TextVectorizer
        modules['sklearn.feature_extraction'].DictVectorizer = DictVectorizer
        modules['sklearn.linear_model'].LogisticRegression = LogisticRegression
        modules['sklearn.exceptions'].ConvergenceWarning = type('ConvergenceWarning', (Warning,), {})
        stack = ExitStack()
        stack.enter_context(patch.dict(sys.modules, modules))
        stack.enter_context(patch.object(experiment, 'ARMS', ['text', 'text_trace_balanced', 'flat_graph', 'typed_capped']))
        stack.enter_context(patch.object(experiment, 'CS', [.1, 1]))
        stack.enter_context(patch.object(experiment, 'libraries', return_value={'python': 'synthetic'}))
        stack.enter_context(patch.object(experiment, 'source_hashes', return_value={'runner': 'fixed'}))
        stack.enter_context(patch.object(experiment, 'context_matrices', side_effect=contexts))
        stack.enter_context(patch.object(experiment, 'design', side_effect=lambda arm, text, *args: text))
        stack.enter_context(patch.object(experiment, 'grouped_bootstrap_delta', return_value={'synthetic': True}))
        stack.enter_context(redirect_stdout(io.StringIO()))
        return stack

    def test_load_inputs_excludes_question_records_and_other_splits(self):
        original_open = Path.open

        def guarded(path, *args, **kwargs):
            if path.parent == self.labels:
                raise AssertionError('Input loader opened labels')
            return original_open(path, *args, **kwargs)

        with patch.object(Path, 'open', guarded):
            _, traces = experiment.load_inputs(self.dataset, self.splits, {'train', 'validation'})
        self.assertEqual(list(traces), ['tr', 'va'])
        self.assertEqual([e['event_id'] for rows in traces.values() for e in rows],
                         ['tr:step:0', 'tr:step:1', 'va:step:0', 'va:step:1'])

    def test_hash_mismatch_and_noncontiguous_candidates_fail(self):
        logs = self.dataset / 'logs.jsonl'
        logs.write_text(logs.read_text() + '\n')
        with self.assertRaisesRegex(ValueError, 'Corpus hash'):
            experiment.load_inputs(self.dataset, self.splits, {'train'})
        rows = [e for e in self.events if e['event_id'] != 'tr:step:0']
        logs.write_text(''.join(json.dumps(e) + '\n' for e in rows))
        manifest = json.loads(self.splits.read_text())
        manifest['source_logs_sha256'] = experiment.digest(logs)
        self.splits.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'noncontiguous'):
            experiment.load_inputs(self.dataset, self.splits, {'train'})

    def test_labels_require_exact_split_and_trace_local_target(self):
        events = [e for e in self.events if e['event_id'].startswith('tr:step:')]
        self.assertEqual(experiment.labels_for(self.labels / 'train.json', events, {'tr'}), [1, 0])
        with self.assertRaisesRegex(ValueError, 'intended split'):
            experiment.labels_for(self.labels / 'test.json', events, {'tr'})
        path = self.labels / 'train.json'
        body = json.loads(path.read_text())
        body['cases'][0]['expected'][0]['evidence_event_ids'] = ['va:step:0']
        path.write_text(json.dumps(body))
        with self.assertRaisesRegex(ValueError, 'not a candidate'):
            experiment.labels_for(path, events, {'tr'})

    def test_metadata_preserves_named_agent_despite_user_role(self):
        event = {'event_id': 'one', 'trace_id': 'trace', 'agent_id': 'peer-agent',
                 'role': 'user', 'text': '{"mistake_step": 999}'}
        row = experiment.local_metadata({'trace': [event]})[0]
        self.assertEqual(row['actor=peer-agent'], 1.)
        self.assertEqual(row['role=user'], 1.)
        self.assertEqual((row['position'], row['first'], row['last']), (0, 1, 1))
        self.assertTrue(all(isinstance(value, (int, float)) for value in row.values()))
        self.assertFalse(any('mistake' in key for key in row))
        position = experiment.local_metadata({'trace': [event]}, position_only=True)[0]
        self.assertFalse(any(key.startswith(('actor=', 'role=')) for key in position))

    def test_development_fits_train_only_and_never_opens_test_labels(self):
        original_open = Path.open

        def guarded(path, *args, **kwargs):
            if path == self.labels / 'test.json':
                raise AssertionError('Development opened held-out labels')
            return original_open(path, *args, **kwargs)

        with self.stub_dependencies(), patch.object(Path, 'open', guarded):
            experiment.develop(self.args())
        self.assertEqual(self.calls['text_fit'], [['train-only source marker 0', 'train-only source marker 1']])
        self.assertEqual(len(self.calls['dict_fit']), 2)
        self.assertTrue(all('actor-va' not in json.dumps(rows) for rows in self.calls['dict_fit']))
        self.assertTrue(all('test-only' not in json.dumps(rows) for rows in self.calls['dict_fit']))
        for rows, labels in self.calls['model_fit']:
            self.assertTrue(all(text.startswith('train-only') for text in rows))
            self.assertEqual(labels, [1, 0])
        self.assertEqual(self.calls['contexts'][0][0], ['tr', 'va'])
        freeze = json.loads((self.root / 'development/frozen.json').read_text())
        self.assertFalse(freeze['test_labels_read'])
        self.assertEqual(freeze['selected_graph_arm'], 'typed_capped')
        self.assertNotIn(freeze['selected_graph_arm'], experiment.LOCAL_ARMS)

    def test_frozen_backend_changes_fail_before_labels_or_model_load(self):
        with self.stub_dependencies():
            experiment.develop(self.args())
            self.backend.write_text('changed after freeze')
            with patch.object(experiment, 'labels_for', side_effect=AssertionError('Labels accessed')):
                with self.assertRaisesRegex(ValueError, 'Frozen'):
                    experiment.test(self.args('test-output', self.root / 'development'))
        self.assertFalse((self.root / 'test-output').exists())

    def test_test_predictions_are_saved_before_any_held_out_label_bytes_are_read(self):
        original_open = Path.open
        output = self.root / 'test-output'
        observed = []

        def guarded(path, *args, **kwargs):
            if path == self.labels / 'test.json':
                saved = json.loads((output / 'predictions.json').read_text())
                self.assertEqual(saved['event_ids'], ['te:step:0', 'te:step:1'])
                self.assertEqual(set(saved['scores']), {'text', 'text_trace_balanced', 'flat_graph', 'typed_capped'})
                self.assertNotIn('labels', saved)
                observed.append(True)
            return original_open(path, *args, **kwargs)

        with self.stub_dependencies():
            experiment.develop(self.args())
            with patch.object(Path, 'open', guarded):
                experiment.test(self.args('test-output', self.root / 'development'))
        self.assertTrue(observed)
        self.assertEqual(self.calls['contexts'][-1][0], ['te'])
        report = json.loads((output / 'test-report.json').read_text())
        self.assertFalse(report['selection_used_test'])
        self.assertEqual(report['selected_graph_arm'], 'typed_capped')

    def test_changed_test_labels_reject_scoring_after_predictions_are_saved(self):
        with self.stub_dependencies():
            experiment.develop(self.args())
            path = self.labels / 'test.json'
            body = json.loads(path.read_text())
            body['cases'][0]['expected'][0]['evidence_event_ids'] = ['te:step:1']
            path.write_text(json.dumps(body))
            with patch.object(experiment, 'labels_for', side_effect=AssertionError('Changed labels reached scorer')):
                with self.assertRaisesRegex(ValueError, 'Test labels changed'):
                    experiment.test(self.args('test-output', self.root / 'development'))
        self.assertTrue((self.root / 'test-output/predictions.json').is_file())
        self.assertFalse((self.root / 'test-output/test-report.json').exists())

    def test_changed_label_receipt_and_invalid_freeze_stage_fail_before_prediction(self):
        with self.stub_dependencies():
            experiment.develop(self.args())
            receipt_path = self.labels / 'manifest.json'
            original = receipt_path.read_text()
            receipt_path.write_text(original + ' ')
            with self.assertRaisesRegex(ValueError, 'Frozen'):
                experiment.test(self.args('test-output', self.root / 'development'))
            self.assertFalse((self.root / 'test-output').exists())
            receipt_path.write_text(original)
            frozen_path = self.root / 'development/frozen.json'
            freeze = json.loads(frozen_path.read_text())
            freeze['stage'] = 'already_tuned_on_test'
            frozen_path.write_text(json.dumps(freeze))
            with self.assertRaisesRegex(ValueError, 'pre-test development freeze'):
                experiment.test(self.args('test-output', self.root / 'development'))
        self.assertFalse((self.root / 'test-output').exists())

    def test_source_changes_during_development_prevent_freezing(self):
        count = 0

        def hashes():
            nonlocal count
            count += 1
            return {'runner': 'original' if count == 1 else 'changed'}

        with self.stub_dependencies(), patch.object(experiment, 'source_hashes', side_effect=hashes):
            with self.assertRaisesRegex(ValueError, 'Source changed during development'):
                experiment.develop(self.args())
        self.assertFalse((self.root / 'development/frozen.json').exists())

    def test_trace_weights_have_equal_effective_mass_and_mean_one(self):
        events = [{'trace_id': trace} for trace, count in [('one', 1), ('two', 2), ('five', 5)]
                  for _ in range(count)]
        labels = [1, 0, 1, 0, 0, 0, 1, 0]
        weights = experiment.trace_weights(events, labels)
        mass = len(events) / 3
        for trace in ('one', 'two', 'five'):
            indices = [i for i, event in enumerate(events) if event['trace_id'] == trace]
            self.assertAlmostEqual(sum(weights[i] for i in indices), mass)
            if len(indices) > 1:
                self.assertAlmostEqual(sum(weights[i] for i in indices if labels[i]), mass / 2)
                self.assertAlmostEqual(sum(weights[i] for i in indices if not labels[i]), mass / 2)
        self.assertAlmostEqual(sum(weights) / len(weights), 1)
        for bad_events, bad_labels in [([], []), (events, []), (events, [0] * len(events)),
                                       (events, [1] * len(events))]:
            with self.subTest(labels=bad_labels), self.assertRaises(ValueError):
                experiment.trace_weights(bad_events, bad_labels)
        with self.stub_dependencies():
            experiment.develop(self.args())
        for options, supplied in zip(self.calls['model_options'], self.calls['sample_weights']):
            if supplied is None:
                self.assertEqual(options['class_weight'], 'balanced')
            else:
                self.assertIsNone(options['class_weight'])
                self.assertEqual(supplied, [1, 1])

    def test_native_partition_validates_all_nodes_and_records_projection(self):
        events = [dict(event_id=f't:step:{i}', trace_id='t', agent_id=actor, role='assistant', text='source')
                  for i, actor in enumerate(['a', 'b', 'a'])]
        directory = self.root / 'native'
        directory.mkdir()
        commands = []

        def native(command, **kwargs):
            commands.append((command, kwargs))
            Path(command[3]).write_text('2 7\n0 7\n1 3\n')
            return SimpleNamespace(returncode=0, stderr='native diagnostic')

        with patch.object(experiment.subprocess, 'run', side_effect=native):
            assignments, receipt = experiment.native_clusters(self.backend, 'trace', events, [(0, 2, .4)], directory, 'parhac')
        self.assertEqual(assignments, [7, 3, 7])
        self.assertEqual((receipt['nodes'], receipt['undirected_edges'], receipt['clusters']), (3, 3, 2))
        command, kwargs = commands[0]
        lines = Path(command[2]).read_text().splitlines()
        self.assertEqual(lines[0], '3 3')
        weights = {(int(i), int(j)): float(w) for i, j, w in (line.split() for line in lines[1:])}
        self.assertAlmostEqual(weights[(0, 2)], .5)
        self.assertEqual(kwargs['env']['PARLAY_NUM_THREADS'], '1')
        self.assertEqual(kwargs['timeout'], 60)

    def test_invalid_native_partitions_and_process_failures_abort(self):
        events = [e for e in self.events if e['event_id'].startswith('tr:step:')]
        for index, payload in enumerate(('0 0\n', '0 0\n0 1\n', '0 0\n2 0\n', '0 0\n1 -1\n', '0 x\n1 1\n')):
            directory = self.root / f'invalid-{index}'
            directory.mkdir()

            def native(command, **kwargs):
                Path(command[3]).write_text(payload)
                return SimpleNamespace(returncode=0, stderr='')

            with self.subTest(payload=payload), patch.object(experiment.subprocess, 'run', side_effect=native):
                with self.assertRaises(ValueError):
                    experiment.native_clusters(self.backend, 'tr', events, [], directory, 'correlation')
        directory = self.root / 'native-error'
        directory.mkdir()
        with patch.object(experiment.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stderr='failed')):
            with self.assertRaisesRegex(RuntimeError, 'Native clustering failed'):
                experiment.native_clusters(self.backend, 'tr', events, [], directory, 'parhac')


if __name__ == '__main__':
    unittest.main()
