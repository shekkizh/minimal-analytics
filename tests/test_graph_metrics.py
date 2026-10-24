"""Independent numerical controls for ranking and held-out evaluation metrics."""
import itertools
import json
import math
import unittest

from minianalytics.graph_metrics import (
    binary_metrics, grouped_bootstrap_delta, ranking_metrics, select_f1_threshold,
)


class BinaryMetricsTests(unittest.TestCase):
    def test_threshold_is_inclusive_and_confusion_rates_match(self):
        result = binary_metrics([1, 0, 1, 0], [.9, .8, .5, .1], threshold=.5)
        self.assertEqual({key: result[key] for key in ('tp', 'fp', 'tn', 'fn')},
                         {'tp': 2, 'fp': 1, 'tn': 1, 'fn': 0})
        self.assertAlmostEqual(result['precision'], 2 / 3)
        self.assertEqual(result['recall'], 1)
        self.assertEqual(result['f1'], .8)
        self.assertEqual(result['roc_auc'], .75)
        self.assertAlmostEqual(result['average_precision'], 5 / 6)

    def test_tied_areas_use_half_concordance_and_full_precision_step(self):
        result = binary_metrics([1, 0, 1, 0], [.9, .9, .1, .1])
        self.assertEqual(result['roc_auc'], .5)
        self.assertEqual(result['average_precision'], .5)
        # Trapezoidal PR integration would give another value for this tie.
        self.assertEqual(binary_metrics([0, 0, 1], [0, 0, 0])['average_precision'], 1 / 3)

    def test_auc_matches_independent_pairwise_definition(self):
        for labels in itertools.product((0, 1), repeat=4):
            for scores in itertools.product((-1, 0, 2), repeat=4):
                positives = [score for label, score in zip(labels, scores) if label]
                negatives = [score for label, score in zip(labels, scores) if not label]
                expected = (sum((a > b) + .5 * (a == b) for a in positives for b in negatives)
                            / (len(positives) * len(negatives))) if positives and negatives else None
                self.assertEqual(binary_metrics(labels, scores)['roc_auc'], expected)

    def test_order_reversal_does_not_change_tied_metrics(self):
        labels, scores = [1, 0, 1, 0, 1], [.2, .3, .2, .3, .9]
        self.assertEqual(binary_metrics(labels, scores),
                         binary_metrics(reversed(labels), reversed(scores)))

    def test_empty_and_single_class_denominators_are_explicit(self):
        empty = binary_metrics([], [])
        self.assertEqual(empty['n'], 0)
        for key in ('precision', 'recall', 'f1', 'roc_auc', 'average_precision'):
            self.assertIsNone(empty[key])
        negative = binary_metrics([0, 0], [.1, .2])
        self.assertEqual(negative['tn'], 2)
        self.assertIsNone(negative['precision'])
        self.assertIsNone(negative['recall'])
        self.assertIsNone(negative['f1'])
        self.assertIsNone(negative['roc_auc'])
        self.assertIsNone(negative['average_precision'])
        wrong_positive = binary_metrics([0], [1])
        self.assertEqual(wrong_positive['precision'], 0)
        self.assertEqual(wrong_positive['f1'], 0)
        positive = binary_metrics([1, 1], [.1, .2])
        self.assertIsNone(positive['precision'])
        self.assertEqual(positive['recall'], 0)
        self.assertEqual(positive['f1'], 0)
        self.assertIsNone(positive['roc_auc'])
        self.assertEqual(positive['average_precision'], 1)

    def test_scores_need_not_be_probabilities_and_none_predicts_no_positives(self):
        result = binary_metrics([True, False], [-2, -3], threshold=-2)
        self.assertEqual(result['f1'], 1)
        self.assertEqual(result['roc_auc'], 1)
        none = binary_metrics([1, 0], [1e308, -1e308], threshold=None)
        self.assertEqual(none['tp'] + none['fp'], 0)
        self.assertEqual(none['f1'], 0)
        self.assertEqual(json.loads(json.dumps(none, allow_nan=False))['threshold'], None)

    def test_large_integer_scores_do_not_become_artificial_float_ties(self):
        high, low = 2 ** 53 + 1, 2 ** 53
        result = binary_metrics([1, 0], [high, low], threshold=high)
        self.assertEqual(result['roc_auc'], 1)
        self.assertEqual(result['f1'], 1)
        self.assertEqual(select_f1_threshold([1, 0], [high, low])['threshold'], high)

    def test_invalid_labels_scores_thresholds_and_lengths_are_rejected(self):
        for label in (-1, 2, .5, 1.0, None, '1'):
            with self.subTest(label=label), self.assertRaises(ValueError):
                binary_metrics([label], [0])
        for value in (True, float('nan'), float('inf'), -float('inf'), '1', None, 10 ** 1000):
            with self.subTest(score=value), self.assertRaises(ValueError):
                binary_metrics([1], [value])
            if value is not None:
                with self.subTest(threshold=value), self.assertRaises(ValueError):
                    binary_metrics([1], [1], threshold=value)
        with self.assertRaises(ValueError):
            binary_metrics([1], [])


class ThresholdTests(unittest.TestCase):
    def test_validation_selection_prefers_conservative_equal_f1(self):
        # Prefix sizes 1 and 4 both give F1=2/3; select fewer positives.
        selected = select_f1_threshold([1, 0, 0, 1], [4, 3, 2, 1])
        self.assertEqual(selected['threshold'], 4)
        self.assertAlmostEqual(selected['metrics']['f1'], 2 / 3)
        self.assertEqual(selected['reason'], 'maximum_validation_f1')

    def test_tied_scores_are_never_split_to_improve_f1(self):
        selected = select_f1_threshold([0, 1, 0], [.9, .9, .1])
        self.assertEqual(selected['threshold'], .9)
        self.assertEqual(selected['metrics']['fp'], 1)
        self.assertEqual(selected['metrics']['tp'], 1)
        self.assertEqual(selected, select_f1_threshold([0, 1, 0][::-1], [.9, .9, .1][::-1]))

    def test_no_positive_validation_is_not_claimed_to_be_tuned(self):
        self.assertEqual(select_f1_threshold([], [])['reason'], 'empty_validation')
        result = select_f1_threshold([0, 0], [-1, 1])
        self.assertEqual(result['reason'], 'no_positive_validation')
        self.assertIsNone(result['threshold'])
        positive = select_f1_threshold([1, 1], [-1, 1])
        self.assertEqual(positive['threshold'], -1)
        self.assertEqual(positive['metrics']['f1'], 1)

    def test_selection_matches_exhaustive_threshold_candidates(self):
        for labels in itertools.product((0, 1), repeat=4):
            if not any(labels):
                continue
            for scores in itertools.product((-.5, .5, 1.5), repeat=4):
                candidates = sorted(set(scores), reverse=True)
                best = max(candidates, key=lambda threshold: binary_metrics(labels, scores, threshold)['f1'])
                self.assertEqual(select_f1_threshold(labels, scores)['threshold'], best)


class RankingTests(unittest.TestCase):
    def test_trace_macro_is_not_node_weighted_or_cross_trace_auc(self):
        result = ranking_metrics(['a', 'a', 'b', 'b', 'b', 'b'],
                                 [1, 0, 1, 0, 0, 0], [1, 0, 5, 8, 7, 6])
        self.assertEqual(result['macro']['top1'], .5)
        self.assertEqual(result['macro']['top3'], .5)
        self.assertEqual(result['macro']['mrr'], .625)
        self.assertEqual(result['macro']['roc_auc'], .5)
        self.assertEqual(result['defined_trace_counts']['mrr'], 2)

    def test_ranking_ties_equal_enumeration_over_possible_orders(self):
        for labels in itertools.product((0, 1), repeat=4):
            if not any(labels):
                continue
            permutations = list(itertools.permutations(labels))
            expected = {
                'top1': sum(any(row[:1]) for row in permutations) / len(permutations),
                'top3': sum(any(row[:3]) for row in permutations) / len(permutations),
                'mrr': sum(1 / (row.index(1) + 1) for row in permutations) / len(permutations),
            }
            result = ranking_metrics(['trace'] * 4, labels, [.2] * 4)['per_trace']['trace']
            for key, value in expected.items():
                self.assertAlmostEqual(result[key], value, msg=(labels, key))

    def test_mrr_accounts_for_untied_negatives_before_positive_tie(self):
        result = ranking_metrics(['a'] * 5, [0, 0, 1, 0, 0], [3, 2, 1, 1, 1])
        self.assertEqual(result['macro']['top1'], 0)
        self.assertAlmostEqual(result['macro']['top3'], 1 / 3)
        self.assertAlmostEqual(result['macro']['mrr'], (1 / 3 + 1 / 4 + 1 / 5) / 3)

    def test_missing_positive_and_single_class_trace_counts_are_reported(self):
        result = ranking_metrics(['negative', 'positive', 'mixed', 'mixed'],
                                 [0, 1, 0, 1], [1, 1, 0, 1])
        self.assertIsNone(result['per_trace']['negative']['top1'])
        self.assertEqual(result['per_trace']['positive']['top3'], 1)
        self.assertIsNone(result['per_trace']['positive']['roc_auc'])
        self.assertEqual(result['defined_trace_counts']['top1'], 2)
        self.assertEqual(result['defined_trace_counts']['roc_auc'], 1)
        self.assertEqual(result['macro']['roc_auc'], 1)
        empty = ranking_metrics([], [], [])
        self.assertEqual(empty['trace_count'], 0)
        self.assertTrue(all(value is None for value in empty['macro'].values()))

    def test_bad_trace_ids_and_mismatched_lengths_are_rejected(self):
        for trace in ('', '  ', None, 1):
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                ranking_metrics([trace], [1], [1])
        with self.assertRaises(ValueError):
            ranking_metrics([], [1], [1])


class BootstrapTests(unittest.TestCase):
    def test_identical_methods_give_zero_paired_interval_reproducibly(self):
        args = ([0, 1, 0, 1], [.1, .8, .4, .5], [.1, .8, .4, .5], ['a', 'a', 'b', 'b'])
        first = grouped_bootstrap_delta(*args, samples=50, seed=17)
        self.assertEqual(first, grouped_bootstrap_delta(*args, samples=50, seed=17))
        self.assertEqual((first['estimate'], first['lower'], first['upper']), (0, 0, 0))
        self.assertEqual(first['valid_samples'], 50)
        self.assertEqual(first['reason'], 'paired_group_percentile')

    def test_interval_direction_is_b_minus_a_and_preserves_whole_groups(self):
        result = grouped_bootstrap_delta([0] * 3 + [1] * 3, [1] * 3 + [0] * 3,
                                         [0] * 3 + [1] * 3, ['negative'] * 3 + ['positive'] * 3,
                                         samples=1000, seed=9)
        self.assertEqual((result['estimate'], result['lower'], result['upper']), (1, 1, 1))
        # Group resampling draws a single-class replicate about half the time.
        self.assertGreater(result['undefined_samples'], 400)
        self.assertLess(result['undefined_samples'], 600)
        self.assertEqual(result['valid_samples'] + result['undefined_samples'], 1000)

    def test_single_group_or_undefined_point_has_no_interval(self):
        one = grouped_bootstrap_delta([0, 1], [0, 1], [1, 0], ['a', 'a'])
        self.assertEqual(one['reason'], 'fewer_than_two_groups')
        self.assertIsNone(one['lower'])
        empty = grouped_bootstrap_delta([], [], [], [])
        self.assertEqual(empty['reason'], 'undefined_point_estimate')
        self.assertIsNone(empty['estimate'])
        self.assertEqual(empty['valid_samples'], 0)

    def test_frozen_thresholds_are_used_for_f1(self):
        result = grouped_bootstrap_delta([0, 1, 0, 1], [.1, .2, .1, .2], [.1, .2, .1, .2],
                                         ['a', 'a', 'b', 'b'], metric='f1',
                                         threshold_a=.5, threshold_b=.2, samples=20)
        self.assertEqual((result['estimate'], result['lower'], result['upper']), (1, 1, 1))

    def test_macro_trace_bootstrap_counts_repeated_group_traces_with_multiplicity(self):
        # Task a has two traces, both improved by B. Task b has one, worsened.
        # Replicates aa, ab/ba and bb have deltas 1, 1/3 and -1 respectively.
        result = grouped_bootstrap_delta(
            [0, 1] * 3, [1, 0, 1, 0, 0, 1], [0, 1, 0, 1, 1, 0],
            ['task-a'] * 4 + ['task-b'] * 2, metric='top1', averaging='macro_trace',
            trace_ids=['trace-a1'] * 2 + ['trace-a2'] * 2 + ['trace-b'] * 2,
            samples=200, seed=7)
        self.assertAlmostEqual(result['estimate'], 1 / 3)
        self.assertEqual((result['lower'], result['upper']), (-1, 1))
        self.assertEqual(result['trace_count'], 3)
        self.assertEqual(result['defined_traces_a'], 3)
        self.assertEqual(result['valid_samples'], 200)

    def test_macro_auc_and_mrr_use_trace_scales_and_tie_expectations(self):
        args = ([0, 1, 0, 1], [0, 1, 100, 101], [1, 1, 99, 101], ['a', 'a', 'b', 'b'])
        kwargs = dict(averaging='macro_trace', trace_ids=['one', 'one', 'two', 'two'], samples=30)
        auc = grouped_bootstrap_delta(*args, metric='roc_auc', **kwargs)
        self.assertEqual(auc['point_a'], 1)
        self.assertEqual(auc['point_b'], .75)
        mrr = grouped_bootstrap_delta(*args, metric='mrr', **kwargs)
        self.assertEqual(mrr['point_a'], 1)
        self.assertEqual(mrr['point_b'], .875)

    def test_macro_defined_counts_expose_unavailable_precision(self):
        result = grouped_bootstrap_delta([0, 1, 0, 1], [0, 0, 1, 1], [0, 1, 0, 1],
                                         ['a', 'a', 'b', 'b'], metric='precision',
                                         averaging='macro_trace', trace_ids=['x', 'x', 'y', 'y'], samples=30)
        self.assertEqual(result['defined_traces_a'], 1)
        self.assertEqual(result['defined_traces_b'], 2)
        self.assertGreater(result['undefined_samples'], 0)

    def test_macro_trace_cannot_be_split_across_resampling_groups(self):
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            grouped_bootstrap_delta([0, 1], [0, 1], [1, 0], ['a', 'b'],
                                    averaging='macro_trace', trace_ids=['same', 'same'])

    def test_invalid_bootstrap_arguments_are_rejected(self):
        base = ([0, 1], [0, 1], [1, 0], ['a', 'b'])
        for kwargs in ({'samples': 0}, {'samples': True}, {'seed': .5}, {'metric': 'pr_auc'},
                       {'confidence': 1}, {'confidence': 0}, {'confidence': math.nan},
                       {'averaging': 'wrong'}, {'averaging': 'macro_trace'}, {'metric': 'top1'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                grouped_bootstrap_delta(*base, **kwargs)
        with self.assertRaises(ValueError):
            grouped_bootstrap_delta([0], [0], [1], [])
        with self.assertRaises(ValueError):
            grouped_bootstrap_delta([0], [0], [1], [''])


if __name__ == '__main__':
    unittest.main()
