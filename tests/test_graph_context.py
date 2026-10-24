"""Context construction controls; no claim of semantic relation accuracy."""
from copy import deepcopy
import json
import math
import unittest

from minianalytics.graph_context import KINDS, build_context, build_routed_context


def event(index, actor='a', text=None):
    return {'event_id': f't:step:{index}', 'trace_id': 't', 'agent_id': actor,
            'text': f'event {index}' if text is None else text}


class GraphContextTests(unittest.TestCase):
    def setUp(self):
        self.events = [event(0, 'a'), event(1, 'b'), event(2, 'a'), event(3, 'c')]

    def test_recorded_order_and_same_actor_channels_have_distinct_directions(self):
        result = build_context(self.events, [])
        channels = result['channels']
        self.assertEqual(channels['previous_event'], [[], [[0, 1]], [[1, 1]], [[2, 1]]])
        self.assertEqual(channels['next_event'], [[[1, 1]], [[2, 1]], [[3, 1]], []])
        self.assertEqual(channels['previous_actor'], [[], [], [[0, 1]], []])
        self.assertEqual(channels['next_actor'], [[[2, 1]], [], [], []])
        self.assertEqual([(edge['source'], edge['target']) for edge in result['edges']
                          if edge['kind'] == 'same_actor_next'], [(0, 2)])
        self.assertTrue(all(edge['source'] < edge['target'] for edge in result['edges']))
        self.assertEqual(result['stats']['analysis_mode'], 'retrospective_complete_trace')

    def test_lexical_rows_normalize_and_ledger_has_both_hypothesis_directions(self):
        result = build_context(self.events, [(0, 1, .25), (0, 3, .75)])
        self.assertEqual(result['channels']['lexical'],
                         [[[1, .25], [3, .75]], [[0, 1]], [], [[0, 1]]])
        edges = [edge for edge in result['edges'] if edge['kind'] == 'similar']
        self.assertEqual([(edge['source'], edge['target']) for edge in edges],
                         [(0, 1), (0, 3), (1, 0), (3, 0)])
        self.assertTrue(all(edge['status'] == 'hypothesis' for edge in edges))
        for edge in edges:
            self.assertEqual(edge['evidence']['source_event_id'], self.events[edge['source']]['event_id'])
            self.assertEqual(edge['evidence']['target_event_id'], self.events[edge['target']]['event_id'])
            self.assertEqual(edge['evidence']['source_index'], edge['source'])
            self.assertEqual(edge['evidence']['target_index'], edge['target'])

    def test_flattened_union_uses_maximum_not_sum_of_repeated_neighbor(self):
        result = build_context(self.events, [(0, 1, .4), (0, 2, .8), (0, 3, .5)])
        # Temporal 0-1, actor 0-2 each contribute 1; lexical 0-3 contributes .5.
        self.assertEqual(result['channels']['flattened'][0], [[1, .4], [2, .4], [3, .2]])
        self.assertEqual(result['stats']['channels']['flattened']['candidate_neighbors'], 10)

    def test_cluster_context_excludes_self_and_unassigned_and_flattened(self):
        result = build_context(self.events, [], assignments=[7, None, 7, 7])
        self.assertEqual(result['channels']['cluster'],
                         [[[2, .5], [3, .5]], [], [[0, .5], [3, .5]], [[0, .5], [2, .5]]])
        self.assertNotIn(3, dict(result['channels']['flattened'][0]))
        self.assertFalse(any(edge['kind'] == 'same_cluster' for edge in result['edges']))
        self.assertEqual(result['stats']['channels']['cluster']['isolate_indices'], [1])

    def test_text_cap_selects_highest_raw_weight_then_lowest_index(self):
        events = [event(0, 'a', 'same'), event(1, 'b', 'same'), event(2, 'c', 'target')]
        strong = build_context(events, [(0, 2, .3), (1, 2, .8)], deduplicate=True)
        tied = build_context(events, [(0, 2, .8), (1, 2, .8)], deduplicate=True)
        self.assertEqual(strong['channels']['lexical'][2], [[1, 1]])
        self.assertEqual(tied['channels']['lexical'][2], [[0, 1]])
        self.assertEqual(strong['stats']['channels']['lexical']['candidate_neighbors'], 4)
        self.assertEqual(strong['stats']['channels']['lexical']['retained_neighbors'], 3)
        self.assertEqual(strong['stats']['channels']['lexical']['removed_repeated_text'], 1)
        self.assertIn('not verified common origin', strong['stats']['deduplication_scope'])

    def test_text_cap_changes_context_only_and_does_not_remove_target_identical_text(self):
        events = [event(0, text='same'), event(1, text='same'), event(2, text='same')]
        original = build_context(events, [(0, 1, .5), (0, 2, .5)], assignments=[0, 0, 0])
        capped = build_context(events, [(0, 1, .5), (0, 2, .5)], assignments=[0, 0, 0], deduplicate=True)
        self.assertEqual(original['edges'], capped['edges'])
        self.assertEqual(capped['channels']['cluster'][2], [[0, 1]])
        self.assertEqual(capped['channels']['previous_event'][1], [[0, 1]])
        self.assertEqual(capped['channels']['lexical'][0], [[1, 1]])
        self.assertEqual(capped['channels']['lexical'][2], [[0, 1]])

    def test_text_cap_does_not_normalize_whitespace_case_or_unicode(self):
        events = [event(0, text='same'), event(1, text='same '), event(2, text='Same'),
                  event(3, text='é'), event(4, text='e\u0301'), event(5, text='target')]
        result = build_context(events, [(i, 5, 1) for i in range(5)], deduplicate=True)
        self.assertEqual(len(result['channels']['lexical'][5]), 5)

    def test_actor_ids_are_exact_envelope_matches(self):
        result = build_context([event(0, 'Alice'), event(1, 'alice'), event(2, 'Alice')], [])
        self.assertEqual(result['channels']['previous_actor'], [[], [], [[0, 1]]])

    def test_input_is_not_modified_and_similarity_order_does_not_matter(self):
        events = deepcopy(self.events)
        pairs = [(0, 3, .4), (1, 2, .2)]
        first = build_context(events, pairs)
        self.assertEqual(events, self.events)
        self.assertEqual(first, build_context(events, reversed(pairs)))
        events[0]['event_id'] = 'mutated'
        self.assertEqual(first['edges'][0]['source_event_id'], 't:step:0')

    def test_empty_singleton_and_channel_isolates_have_well_defined_shapes(self):
        empty = build_context([], [], assignments=[])
        self.assertEqual(empty['channels'], {kind: [] for kind in KINDS})
        self.assertEqual(empty['edges'], [])
        self.assertIsNone(empty['stats']['trace_id'])
        single = build_context([event(0)], [], assignments=[0], deduplicate=True)
        self.assertEqual(single['channels'], {kind: [[]] for kind in KINDS})
        for stats in single['stats']['channels'].values():
            self.assertEqual(stats['candidate_neighbors'], 0)
            self.assertEqual(stats['isolate_indices'], [0])

    def test_normalization_is_finite_and_avoids_overflow(self):
        result = build_context(self.events, [(0, 1, 1e308), (0, 2, 1e308), (0, 3, 1e308)])
        self.assertEqual(result['channels']['lexical'][0], [[1, 1 / 3], [2, 1 / 3], [3, 1 / 3]])
        json.dumps(result, allow_nan=False)
        for rows in result['channels'].values():
            for i, row in enumerate(rows):
                self.assertNotIn(i, dict(row))
                if row:
                    self.assertAlmostEqual(math.fsum(weight for _, weight in row), 1)

    def test_invalid_event_identity_text_or_cross_trace_is_rejected(self):
        for changes in ({'event_id': ''}, {'trace_id': None}, {'agent_id': ' '}, {'text': 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                build_context([event(0) | changes], [])
        for events in ([event(0), event(0)], [event(0), event(1) | {'trace_id': 'another'}], [None]):
            with self.subTest(events=events), self.assertRaises(ValueError):
                build_context(events, [])

    def test_invalid_similarity_pairs_or_weights_are_rejected(self):
        bad = [(1, 0, .5), (0, 0, .5), (-1, 2, .5), (0, 4, .5), (True, 2, .5),
               (0, 1.0, .5), (0, 1, 0), (0, 1, -1), (0, 1, True), (0, 1, math.nan),
               (0, 1, math.inf), (0, 1, '1'), (0, 1, 10 ** 1000), (0, 1)]
        for row in bad:
            with self.subTest(row=row), self.assertRaises(ValueError):
                build_context(self.events, [row])
        with self.assertRaisesRegex(ValueError, 'Duplicate similarity'):
            build_context(self.events, [(0, 1, .4), (0, 1, .8)])

    def test_invalid_cluster_assignments_and_deduplicate_flags_are_rejected(self):
        for assignments in ([1], [None, True, 1, 2], [1, 2, [], 3], [1, 2, '', 3], [1, 2, 3.0, 4]):
            with self.subTest(assignments=assignments), self.assertRaises(ValueError):
                build_context(self.events, [], assignments=assignments)
        for deduplicate in (0, 1, None, 'yes'):
            with self.subTest(deduplicate=deduplicate), self.assertRaises(ValueError):
                build_context(self.events, [], deduplicate=deduplicate)


class RoutedContextTests(unittest.TestCase):
    def test_known_display_roles_share_canonical_actor_but_keep_raw_evidence(self):
        events = [event(0, 'Orchestrator (thought)'), event(1, 'Orchestrator (-> WebSurfer)'),
                  event(2, 'WebSurfer'), event(3, 'Orchestrator (termination condition)')]
        result = build_routed_context(events)
        self.assertEqual(result['channels']['previous_canonical_actor'], [[], [[0, 1]], [], [[1, 1]]])
        self.assertEqual(result['channels']['next_canonical_actor'], [[[1, 1]], [[3, 1]], [], []])
        self.assertEqual(result['stats']['canonical_actor_ids'],
                         ['Orchestrator', 'Orchestrator', 'WebSurfer', 'Orchestrator'])
        link = next(edge for edge in result['edges'] if edge['kind'] == 'addressed_role_match')
        self.assertEqual((link['source'], link['target']), (1, 2))
        self.assertEqual(link['status'], 'hypothesis')
        self.assertEqual(link['evidence']['source_raw_role'], 'Orchestrator (-> WebSurfer)')
        self.assertEqual(link['evidence']['target_raw_role'], 'WebSurfer')
        self.assertEqual(link['evidence']['source_event_id'], events[1]['event_id'])
        self.assertEqual(link['evidence']['target_event_id'], events[2]['event_id'])
        self.assertEqual(result['stats']['normalized_roles'], 3)

    def test_next_matching_role_can_follow_intervening_thought_and_other_actor(self):
        events = [event(0, 'Orchestrator (-> WebSurfer)'), event(1, 'Orchestrator (thought)'),
                  event(2, 'Assistant'), event(3, 'WebSurfer'), event(4, 'WebSurfer')]
        result = build_routed_context(events)
        self.assertEqual(result['channels']['addressed_request'], [[], [], [], [[0, 1]], []])
        self.assertEqual(result['channels']['addressed_response'], [[[3, 1]], [], [], [], []])
        self.assertEqual(result['stats']['matched_routes'], 1)
        self.assertEqual(result['stats']['unmatched_request_indices'], [])
        self.assertTrue(all(edge['source'] < edge['target'] for edge in result['edges']))

    def test_pending_replacement_abandons_old_request_and_reports_it(self):
        events = [event(0, 'Orchestrator (-> Assistant)'), event(1, 'Orchestrator (thought)'),
                  event(2, 'Orchestrator (-> Assistant)'), event(3, 'Assistant')]
        result = build_routed_context(events)
        self.assertEqual(result['channels']['addressed_response'][0], [])
        self.assertEqual(result['channels']['addressed_response'][2], [[3, 1]])
        self.assertEqual(result['channels']['addressed_request'][3], [[2, 1]])
        self.assertEqual(result['stats']['overwritten_request_indices'], [0])
        self.assertEqual(result['stats']['routed_messages'], 2)

    def test_different_recipients_have_separate_pending_requests(self):
        events = [event(0, 'Orchestrator (-> Assistant)'), event(1, 'Orchestrator (-> WebSurfer)'),
                  event(2, 'Assistant'), event(3, 'WebSurfer')]
        result = build_routed_context(events)
        self.assertEqual(result['channels']['addressed_request'], [[], [], [[0, 1]], [[1, 1]]])
        self.assertEqual(result['stats']['overwritten_request_indices'], [])
        self.assertEqual(result['stats']['matched_routes'], 2)

    def test_free_text_routes_and_unrecognized_display_roles_are_not_interpreted(self):
        actors = ['Alice (thought)', 'orchestrator (thought)', 'Orchestrator (commentary)',
                  'Orchestrator (-> Assistant) suffix', ' Orchestrator (thought)',
                  'Orchestrator (-> Assistant )', 'Orchestrator (-> )', 'Assistant']
        events = [event(i, actor, text='Orchestrator (-> Assistant)') for i, actor in enumerate(actors)]
        result = build_routed_context(events)
        self.assertEqual(result['stats']['canonical_actor_ids'], actors)
        self.assertEqual(result['stats']['normalized_roles'], 0)
        self.assertEqual(result['stats']['routed_messages'], 0)
        self.assertTrue(all(not row for row in result['channels']['addressed_request']))

    def test_matching_is_case_sensitive_and_aliases_are_not_inferred(self):
        events = [event(0, 'Orchestrator (-> ComputerTerminal)'), event(1, 'Computer_terminal'),
                  event(2, 'computerterminal'), event(3, 'ComputerTerminal')]
        result = build_routed_context(events)
        self.assertEqual(result['channels']['addressed_response'][0], [[3, 1]])
        self.assertEqual(result['channels']['previous_canonical_actor'], [[], [], [], []])

    def test_canonical_recipient_matching_and_self_routes_never_create_self_edges(self):
        events = [event(0, 'Orchestrator (-> Orchestrator)'),
                  event(1, 'Orchestrator (-> Orchestrator)'), event(2, 'Orchestrator (thought)')]
        result = build_routed_context(events)
        self.assertEqual(result['channels']['addressed_response'][0], [])
        self.assertEqual(result['channels']['addressed_response'][1], [[2, 1]])
        self.assertEqual(result['stats']['overwritten_request_indices'], [0])
        self.assertTrue(all(edge['source'] < edge['target'] for edge in result['edges']))

    def test_unmatched_routes_are_isolated_and_have_explicit_diagnostics(self):
        events = [event(0, 'Orchestrator (-> Missing)'), event(1, 'Orchestrator (thought)')]
        result = build_routed_context(events)
        self.assertEqual(result['stats']['unmatched_request_indices'], [0])
        self.assertEqual(result['stats']['matched_routes'], 0)
        self.assertIn('not delivery', result['stats']['route_semantics'])
        self.assertEqual(result['stats']['analysis_mode'], 'retrospective_complete_trace')
        self.assertEqual(result['stats']['channels']['addressed_request']['isolate_indices'], [0, 1])
        self.assertEqual(build_routed_context([])['stats']['canonical_actor_ids'], [])

    def test_trace_namespace_validation_prevents_cross_trace_or_duplicate_id_links(self):
        for events in ([event(0), event(0)], [event(0), event(1) | {'trace_id': 'another'}]):
            with self.assertRaises(ValueError):
                build_routed_context(events)
        first = build_routed_context([event(0, 'Orchestrator (-> Assistant)')])
        second = build_routed_context([event(0, 'Assistant') | {'trace_id': 'other'}])
        self.assertEqual(first['stats']['matched_routes'], 0)
        self.assertEqual(second['stats']['matched_routes'], 0)

    def test_generic_context_is_unchanged_by_source_specific_adapter(self):
        events = [event(0, 'Orchestrator (thought)'), event(1, 'Orchestrator (-> Assistant)'),
                  event(2, 'Assistant')]
        snapshot = deepcopy(events)
        generic = build_context(events, [])
        build_routed_context(events)
        self.assertEqual(events, snapshot)
        self.assertEqual(build_context(events, []), generic)
        self.assertEqual(generic['channels']['previous_actor'], [[], [], []])


if __name__ == '__main__':
    unittest.main()
