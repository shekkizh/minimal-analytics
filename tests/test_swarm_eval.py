import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.swarm_eval import baseline, read_rows, reference_ids, score, select


class SwarmEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.events = [self.event('e0', 'publish accepted', 0),
                       self.event('e1', 'Other text', 1),
                       self.event('e2', 'publish denied', 2)]
        self.questions = [self.question('positive'), self.question('negative'),
                          self.question('semantic', 'verdict')]
        self.answers = [self.answer('positive', ['e0']), self.answer('negative', []),
                        self.answer('semantic', [], 'verdict')]
        self.write_all()

    def event(self, event_id, text, ordinal, agent='alice', role='model_response'):
        return {'event_id': event_id, 'trace_id': 't', 'agent_id': agent,
                'role': role, 'text': text, 'ordinal': ordinal}

    def question(self, case_id, answer_type='event_set'):
        return {'case_id': case_id, 'trace_id': 't', 'category': 'publication',
                'question': 'Which publish events occurred?', 'answer_type': answer_type}

    def citation(self, event_id='e0'):
        event = next(e for e in self.events if e['event_id'] == event_id)
        return {'event_id': event_id, 'start': 0, 'end': len(event['text']), 'quote': event['text']}

    def answer(self, case_id, event_ids, answer_type='event_set'):
        return {'case_id': case_id, 'trace_id': 't', 'answer_type': answer_type,
                'expected_event_ids': event_ids, 'expected_verdict': 'observed' if answer_type == 'verdict' else None,
                'evidence': [self.citation(e) for e in event_ids], 'rationale': '',
                'annotation_method': 'source_review', 'caveats': []}

    def write_all(self):
        for name, rows in [('events', self.events), ('questions', self.questions), ('answers', self.answers)]:
            folder = self.root / name
            folder.mkdir(exist_ok=True)
            (folder / 'validation.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))

    def prediction(self, case_id, ids, verdict=None, evidence=None):
        return {'case_id': case_id, 'event_ids': ids, 'verdict': verdict,
                'evidence': evidence if evidence is not None else [self.citation(e) for e in ids]}

    def test_missing_cases_are_uncovered_and_empty_gold_can_be_correct(self):
        result = score(self.root, [self.prediction('negative', [])])
        self.assertEqual(result['case_coverage'], 1/3)
        self.assertEqual(result['event_sets']['exact_accuracy'], 1)
        self.assertEqual(result['event_sets']['all_case_confirmed_exact_accuracy'], .5)
        self.assertIsNone(result['event_sets']['micro_recall'])
        self.assertEqual(result['missing_case_ids'], ['positive', 'semantic'])
        self.assertEqual(result['cases_by_type']['verdict']['assessed'], 0)
        self.assertIsNone(result['verdicts']['accuracy'])
        self.assertEqual(result['verdicts']['all_case_confirmed_accuracy'], 0)

    def test_event_accuracy_verdict_and_evidence_validity_are_separate(self):
        incorrect_span = {**self.citation(), 'end': 3}
        predictions = [self.prediction('positive', ['e0', 'e1'], evidence=[incorrect_span]),
                       self.prediction('negative', []),
                       self.prediction('semantic', [], 'observed')]
        result = score(self.root, predictions)
        self.assertEqual(result['case_coverage'], 1)
        self.assertEqual(result['event_sets']['exact_accuracy'], .5)
        self.assertEqual(result['event_sets']['micro_precision'], .5)
        self.assertEqual(result['event_sets']['micro_recall'], 1)
        self.assertEqual(result['verdicts']['accuracy'], 1)
        self.assertEqual(result['evidence']['span_validity'], 0)
        self.assertEqual(result['evidence']['annotated_decisive_event_recall'], 0)
        predictions[0]['evidence'] = [self.citation()]
        self.assertEqual(score(self.root, predictions)['evidence']['annotated_decisive_event_recall'], 1)

    def test_duplicate_and_unknown_cases_are_rejected(self):
        prediction = self.prediction('positive', ['e0'])
        for predictions in ([prediction, prediction], [self.prediction('invented', [])]):
            with self.subTest(predictions=predictions), self.assertRaises(ValueError):
                score(self.root, predictions)
        prediction['event_ids'] = ['e0', 'e0']
        with self.assertRaises(ValueError):
            score(self.root, [prediction])

    def test_unknown_and_cross_trace_citations_are_invalid(self):
        self.events.append({**self.event('elsewhere', 'publish accepted', 0), 'trace_id': 'other'})
        self.write_all()
        citations = [{**self.citation(), 'event_id': 'missing'},
                     {**self.citation(), 'event_id': 'elsewhere'},
                     {**self.citation(), 'event_id': []},
                     {**self.citation(), 'start': False}]
        result = score(self.root, [self.prediction('positive', ['e0'], evidence=citations)])
        self.assertEqual(result['event_sets']['exact_accuracy'], 1)
        self.assertEqual(result['evidence']['valid_spans'], 0)

    def test_reported_usage_rejects_invalid_values_and_keeps_missing_distinct(self):
        prediction = {**self.prediction('positive', ['e0']), 'input_tokens': 12}
        result = score(self.root, [prediction])
        self.assertEqual(result['reported_usage']['input_tokens'], 12)
        self.assertEqual(result['cases_reporting_usage']['input_tokens'], 1)
        self.assertEqual(result['cases_reporting_usage']['output_tokens'], 0)
        for value in (-1, True, float('nan'), float('inf')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                score(self.root, [{**prediction, 'input_tokens': value}])

    def test_selection_never_opens_answers_and_budget_is_explicit(self):
        original = Path.open
        def guarded(path, *args, **kwargs):
            if 'answers' in path.parts:
                raise AssertionError('Selector attempted to read gold')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded):
            result = select(self.root, 'lexical', 16)[0]
        self.assertEqual([e['event_id'] for e in result['events']], ['e0'])
        self.assertLessEqual(result['coverage']['selected_chars'], 16)
        self.assertEqual(result['events'][0]['start'], 0)
        self.assertEqual(result['events'][0]['end'], len(self.events[0]['text']))
        self.assertEqual(result['coverage']['unselected_event_ids'], ['e1', 'e2'])

    def test_zero_budget_oversize_skip_and_full_ignores_budget(self):
        zero = select(self.root, 'lexical', 0)[0]
        self.assertEqual(zero['events'], [])
        self.assertEqual(zero['coverage']['oversized_event_ids'], ['e0', 'e1', 'e2'])
        self.events[0]['text'] = 'publish ' * 20
        self.write_all()
        small = select(self.root, 'lexical', 15)[0]
        self.assertEqual([e['event_id'] for e in small['events']], ['e2'])
        self.assertEqual(small['coverage']['oversized_event_ids'], ['e0'])
        full = select(self.root, 'full', 0)[0]
        self.assertEqual(len(full['events']), 3)
        self.assertIsNone(full['coverage']['budget_chars'])
        with self.assertRaises(ValueError):
            select(self.root, 'linked', -1)

    def test_linked_retrieval_expands_explicit_ids_before_other_seeds(self):
        self.events = [self.event('e0', '{"call_id":"call-xyz","text":"publish"}', 0),
                       self.event('e1', 'publish ' * 4, 1, 'bob'),
                       self.event('e2', '{"toolCallId":"call-xyz"}', 2, 'carol')]
        self.write_all()
        budget = len(self.events[0]['text']) + len(self.events[2]['text'])
        lexical = select(self.root, 'lexical', budget)[0]
        linked = select(self.root, 'linked', budget)[0]
        self.assertEqual([e['event_id'] for e in lexical['events']], ['e0', 'e2'])
        self.assertEqual([e['event_id'] for e in linked['events']], ['e0', 'e2'])
        # At a larger budget the second lexical seed fits, but the linked event
        # consumes that capacity first; this tests order rather than coincidence.
        budget = len(self.events[0]['text']) + len(self.events[1]['text'])
        self.assertEqual([e['event_id'] for e in select(self.root, 'lexical', budget)[0]['events']], ['e0', 'e1'])
        self.assertEqual([e['event_id'] for e in select(self.root, 'linked', budget)[0]['events']], ['e0', 'e2'])

    def test_short_ids_and_high_fanout_joins_are_suppressed(self):
        self.assertEqual(reference_ids('{"id":"a","call_id":"short"}'), set())
        self.events = [self.event('e0', '{"id":"shared-id","text":"publish bonus"}', 0, 'a0'),
                       self.event('e1', 'publish' + ' ' * 40, 1, 'a1')]
        self.events.extend(self.event(f'e{i}', '{"id":"shared-id"}', i, f'a{i}') for i in range(2, 35))
        self.questions[0]['question'] = 'publish bonus'
        self.write_all()
        budget = len(self.events[0]['text']) + len(self.events[1]['text'])
        result = select(self.root, 'linked', budget)[0]
        self.assertEqual([e['event_id'] for e in result['events']], ['e0', 'e1'])
        self.assertEqual(result['coverage']['link_policy']['suppressed_high_fanout_ids'], 1)

    def test_retrieval_indexes_are_reused_across_questions(self):
        from scripts.swarm_eval import retrieval_index
        with patch('scripts.swarm_eval.retrieval_index', wraps=retrieval_index) as indexed:
            select(self.root, 'linked', 20)
            self.assertEqual(indexed.call_count, 1)

    def test_parquet_fallback_and_clear_optional_dependency_error(self):
        path = self.root / 'external.jsonl'
        path.with_suffix('.parquet').touch()
        parquet = SimpleNamespace(read_table=lambda source: SimpleNamespace(to_pylist=lambda: [{'path': str(source)}]))
        with patch.dict('sys.modules', {'pyarrow': SimpleNamespace(parquet=parquet)}):
            self.assertEqual(read_rows(path), [{'path': str(path.with_suffix('.parquet'))}])
            self.assertEqual(read_rows(path.with_suffix('.parquet')), read_rows(path))
        with patch.dict('sys.modules', {'pyarrow': None}):
            with self.assertRaisesRegex(RuntimeError, 'pip install pyarrow'):
                read_rows(path)

    def test_baseline_uses_service_results_and_omits_semantic_cases(self):
        service = {'seq': 0, 'author': 'alice', 'op': 'publish', 'result': {'receipt': 'ok'}}
        self.events.append(self.event('service', json.dumps(service), 3, role='service'))
        self.questions[1]['category'] = 'permission_denial'
        self.write_all()
        # Selection and baseline do not depend on access to labels.
        (self.root / 'answers/validation.jsonl').unlink()
        predictions = baseline(self.root)
        self.assertEqual(len(predictions), 2)
        self.assertEqual(predictions[0]['event_ids'], ['service'])
        self.assertEqual(predictions[1]['event_ids'], [])
        self.assertEqual(predictions[0]['evidence'][0]['quote'], json.dumps(service))

    def test_baseline_abstains_when_service_stream_is_absent(self):
        self.assertEqual(baseline(self.root), [])


if __name__ == '__main__':
    unittest.main()
