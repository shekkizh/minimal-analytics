"""Structural controls for an illustrative graph; not semantic validation."""
from dataclasses import replace
import json
import unittest

from minianalytics.swarm_graph import Event, Graph, Relation, Seed, Span


class SwarmGraphTests(unittest.TestCase):
    def setUp(self):
        self.events = [Event('a', 'trace', 'alpha evidence'),
                       Event('b', 'trace', 'beta evidence'),
                       Event('c', 'trace', 'gamma evidence')]
        self.span = Span('a', 0, 5, 'alpha')

    def relation(self, **updates):
        values = dict(source='a', target='b', kind='same_episode', status='observed',
                      confidence=.7, evidence=(self.span,), origin='observation-1')
        return Relation(**(values | updates))

    def test_projection_keeps_isolates_and_preserves_canonical_direction(self):
        relation = self.relation(source='b', target='a')
        graph = Graph(reversed(self.events), [relation]).export()
        self.assertEqual(graph['node_map'], {'a': 0, 'b': 1, 'c': 2})
        self.assertEqual(graph['adjacency'], [{'source': 0, 'target': 1, 'weight': .7},
                                             {'source': 1, 'target': 0, 'weight': .7}])
        self.assertEqual(graph['isolate_ids'], ['c'])
        self.assertEqual(graph['directed_relations'][0]['source'], 'b')
        self.assertEqual(graph['directed_relations'][0]['target'], 'a')
        self.assertEqual(json.loads(json.dumps(graph))['node_ids'], ['a', 'b', 'c'])

    def test_reply_copy_order_contradiction_never_define_affinity(self):
        kinds = ('reply', 'copy', 'order', 'contradiction', 'supports_label')
        graph = Graph(self.events, [self.relation(kind=kind) for kind in kinds])
        export = graph.export()
        self.assertFalse(export['adjacency'])
        self.assertEqual(len(export['directed_relations']), len(kinds))
        for kind in kinds:
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                graph.export(weights={kind: 1})

    def test_hypotheses_are_visible_but_opt_in_to_affinity_and_scores(self):
        relations = [self.relation(status='hypothesis'),
                     self.relation(kind='supports_label', status='hypothesis')]
        graph = Graph(self.events, relations)
        self.assertEqual(len(graph.export()['directed_relations']), 2)
        self.assertFalse(graph.export()['adjacency'])
        self.assertEqual(len(graph.export(include_hypotheses=True)['adjacency']), 2)
        self.assertTrue(graph.class_scores({'a': 'work'})['b']['abstained'])
        self.assertEqual(graph.class_scores({'a': 'work'}, include_hypotheses=True)['b']['prediction'], 'work')

    def test_parallel_rows_and_reversed_rows_do_not_amplify_one_origin(self):
        base = self.relation()
        extra = [replace(base, confidence=.2), replace(base, source='b', target='a')]
        expected = Graph(self.events, [base]).export()['adjacency']
        actual = Graph(self.events, [base] * 100 + extra).export()['adjacency']
        self.assertEqual(expected, actual)

    def test_distinct_kinds_have_configurable_weights_and_unknown_origins_pool(self):
        relations = [self.relation(origin=None, confidence=.2),
                     self.relation(origin=None, confidence=.7),
                     self.relation(kind='similar', confidence=.5, origin=None)]
        graph = Graph(self.events, relations)
        self.assertAlmostEqual(graph.export(weights={'same_episode': 2, 'similar': .4})['adjacency'][0]['weight'], 1.6)
        self.assertFalse(graph.export(weights={})['adjacency'])
        self.assertFalse(graph.export(weights={'same_episode': 0})['adjacency'])

    def test_reordering_inputs_does_not_change_export_or_floating_scores(self):
        relations = [self.relation(confidence=confidence, origin=f'origin-{i}')
                     for i, confidence in enumerate([.1, .2, .3, .000000001])]
        relations += [replace(r, kind='supports_label') for r in relations]
        graph = Graph(self.events, relations)
        reordered = Graph(reversed(self.events), reversed(relations))
        self.assertEqual(graph.export(), reordered.export())
        self.assertEqual(graph.class_scores({'a': 'work'}), reordered.class_scores({'a': 'work'}))

    def test_cutoff_ignores_future_nodes_relations_and_evidence(self):
        base = self.relation()
        prefix = Graph(self.events, [base])
        future = Event('0-future', 'trace', 'later observation', 4)
        future_span = Span('0-future', 0, 5, 'later')
        # Later evidence about old endpoints must not influence an earlier graph.
        later = self.relation(confidence=1, origin='new-observation',
                              available_at=4, evidence=(future_span,))
        graph = Graph(self.events + [future], [base, later])
        self.assertEqual(graph.export(cutoff=3), prefix.export(cutoff=3))
        self.assertEqual(graph.export(cutoff=4)['node_ids'][0], '0-future')
        self.assertEqual(graph.export(cutoff=4)['adjacency'][0]['weight'], 1.7)
        with self.assertRaisesRegex(ValueError, 'precedes'):
            Graph(self.events + [future], [replace(later, available_at=3)])
        with self.assertRaisesRegex(ValueError, 'precedes'):
            Graph(self.events + [future], [self.relation(target='0-future')])

    def test_seed_availability_blocks_retrospective_label_leakage(self):
        graph = Graph(self.events, [self.relation(kind='supports_label')])
        seeds = {'a': Seed('work', available_at=5)}
        self.assertTrue(graph.class_scores(seeds, cutoff=4)['b']['abstained'])
        self.assertEqual(graph.class_scores(seeds, cutoff=5)['b']['prediction'], 'work')
        future = Event('future', 'trace', 'future evidence', 6)
        later = self.relation(source='future', kind='supports_label', available_at=6)
        extended = Graph(self.events + [future], [self.relation(kind='supports_label'), later])
        self.assertEqual(graph.class_scores(seeds, cutoff=5),
                         extended.class_scores(seeds | {'future': 'opposing'}, cutoff=5))

    def test_label_votes_are_directed_one_hop_and_do_not_self_seed(self):
        relations = [self.relation(kind='supports_label'),
                     self.relation(source='b', target='c', kind='supports_label')]
        scores = Graph(self.events, relations).class_scores({'a': 'work'})
        self.assertEqual(scores['b']['prediction'], 'work')
        self.assertTrue(scores['a']['abstained'])
        self.assertTrue(scores['c']['abstained'])
        reverse = Graph(self.events, [relations[0]]).class_scores({'b': 'work'})
        self.assertTrue(reverse['a']['abstained'])
        affinity = Graph(self.events, [self.relation()]).class_scores({'a': 'work'})
        self.assertTrue(affinity['b']['abstained'])

    def test_echo_votes_from_different_nodes_share_origin_maximum(self):
        relations = [self.relation(kind='supports_label', target='c', confidence=.7),
                     self.relation(kind='supports_label', source='b', target='c', confidence=.4)]
        seeds = {'a': 'work', 'b': 'work'}
        result = Graph(self.events, relations * 100).class_scores(seeds)['c']
        self.assertEqual(result['scores'], {'work': .7})
        self.assertEqual(result['origin_count'], 1)
        unknown = [replace(r, origin=None) for r in relations]
        self.assertEqual(Graph(self.events, unknown).class_scores(seeds)['c']['scores'], {'work': .7})
        distinct = [relations[0], replace(relations[1], origin='other')]
        result = Graph(self.events, distinct).class_scores(seeds)['c']
        self.assertEqual(result['scores'], {'work': 1.1})
        self.assertEqual(result['origin_count'], 2)
        self.assertIn('not calibrated', result['score_note'])

    def test_conflicting_or_zero_support_abstains_regardless_of_majority(self):
        relations = [self.relation(kind='supports_label', target='c', confidence=1),
                     self.relation(kind='supports_label', source='b', target='c', confidence=.01)]
        scores = Graph(self.events, relations).class_scores({'a': 'one', 'b': 'two'})['c']
        self.assertIsNone(scores['prediction'])
        self.assertEqual(scores['reason'], 'conflicting_labels')
        zero = Graph(self.events, [self.relation(kind='supports_label', confidence=0)])
        self.assertEqual(zero.class_scores({'a': 'one'})['b']['reason'], 'no_support')

    def test_empty_graph_and_self_relations_remain_isolated(self):
        self.assertEqual(Graph([], []).export()['adjacency'], [])
        self.assertEqual(Graph([], []).class_scores({}), {})
        graph = Graph(self.events, [self.relation(target='a'),
                                   self.relation(target='a', kind='supports_label')])
        self.assertEqual(graph.export()['isolate_ids'], ['a', 'b', 'c'])
        self.assertTrue(graph.class_scores({'a': 'one'})['a']['abstained'])

    def test_duplicate_ids_invalid_events_and_cross_trace_joins_are_rejected(self):
        with self.assertRaises(ValueError):
            Graph(self.events + [self.events[0]], [])
        for bad in [Event('', 'trace', 'text'), Event('x', '', 'text'),
                    Event('x', 'trace', None), Event('x', 'trace', 'text', True),
                    Event('x', 'trace', 'text', -1)]:
            with self.subTest(event=bad), self.assertRaises(ValueError):
                Graph([bad], [])
        foreign = Event('foreign', 'another-trace', 'foreign')
        for relation in [self.relation(target='unknown'), self.relation(target='foreign'),
                         self.relation(evidence=(Span('foreign', 0, 7, 'foreign'),))]:
            with self.subTest(relation=relation), self.assertRaises(ValueError):
                Graph(self.events + [foreign], [relation])

    def test_span_quotes_offsets_and_presence_are_validated(self):
        bad_spans = [Span('missing', 0, 1, 'a'), Span('a', 0, 5, 'wrong'),
                     Span('a', 0, 0, ''), Span('a', -1, 1, 'a'),
                     Span('a', 0, 100, 'alpha'), Span('a', True, 5, 'lpha'),
                     Span('a', 0, 5.0, 'alpha')]
        for span in bad_spans:
            with self.subTest(span=span), self.assertRaises(ValueError):
                Graph(self.events, [self.relation(evidence=(span,))])
        with self.assertRaises(ValueError):
            Graph(self.events, [self.relation(evidence=())])
        unicode = Event('unicode', 'trace', 'é 🐝')
        Graph(self.events + [unicode], [self.relation(evidence=(Span('unicode', 2, 3, '🐝'),))])

    def test_bad_numbers_statuses_and_seed_inputs_fail_closed(self):
        graph = Graph(self.events, [])
        for value in [True, -1, float('nan'), float('inf'), float('-inf'), '1', 10 ** 1000]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                Graph(self.events, [self.relation(confidence=value)])
            with self.subTest(weight=value), self.assertRaises(ValueError):
                graph.export(weights={'similar': value})
        for value in [True, -1, 1.2, float('inf')]:
            with self.subTest(cutoff=value), self.assertRaises(ValueError):
                graph.export(cutoff=value)
        for update in [{'confidence': 1.01}, {'status': 'fact'}, {'kind': ''},
                       {'origin': ''}, {'available_at': False}]:
            with self.subTest(update=update), self.assertRaises(ValueError):
                Graph(self.events, [self.relation(**update)])
        for seeds in [{'missing': 'one'}, {'a': ''}, {'a': Seed('one', True)}]:
            with self.subTest(seeds=seeds), self.assertRaises(ValueError):
                graph.class_scores(seeds)
        for value in [0, 1, 'yes']:
            with self.assertRaises(ValueError):
                graph.export(include_hypotheses=value)
            with self.assertRaises(ValueError):
                graph.class_scores({}, include_hypotheses=value)

    def test_overflow_is_rejected_instead_of_emitting_nonfinite_json(self):
        relations = [self.relation(confidence=1, origin='first'),
                     self.relation(confidence=1, origin='second')]
        with self.assertRaises(ValueError):
            Graph(self.events, relations).export(weights={'same_episode': 1e308})

    def test_input_evidence_list_is_snapshotted(self):
        evidence = [self.span]
        graph = Graph(self.events, [self.relation(evidence=evidence)])
        evidence.clear()
        self.assertEqual(len(graph.export()['directed_relations'][0]['evidence']), 1)


if __name__ == '__main__':
    unittest.main()
