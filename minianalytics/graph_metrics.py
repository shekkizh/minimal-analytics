"""Dependency-free binary and per-trace ranking metrics.

Labels are supplied evaluation designations, not claims about causality. A score
is a finite ranking value, not necessarily a probability. Undefined denominators
are represented by None. Average precision uses complete tied-score groups; it
is not trapezoidal PR-AUC. Ranking ties average over their possible orderings.
"""
import math
import random


def _finite(value, name):
    try:
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f'{name} must be a finite number')
        # Preserve exact integer ordering above 2**53 instead of introducing
        # artificial score ties through a conversion to binary64.
        return value
    except OverflowError as exc:
        raise ValueError(f'{name} must be a finite number') from exc


def _validated(labels, scores):
    labels, scores = list(labels), list(scores)
    if len(labels) != len(scores):
        raise ValueError('labels and scores must have equal lengths')
    if any(type(label) not in (int, bool) or label not in (0, 1) for label in labels):
        raise ValueError('labels must be binary integers or booleans')
    return labels, [_finite(score, 'score') for score in scores]


def _groups(labels, scores):
    groups = []
    for score, label in sorted(zip(scores, labels), key=lambda row: row[0], reverse=True):
        if not groups or groups[-1][0] != score:
            groups.append([score, 0, 0])
        groups[-1][1 if label else 2] += 1
    return groups


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _confusion(tp, fp, tn, fn):
    return {'tp': tp, 'fp': fp, 'tn': tn, 'fn': fn,
            'precision': _ratio(tp, tp + fp), 'recall': _ratio(tp, tp + fn),
            'f1': _ratio(2 * tp, 2 * tp + fp + fn)}


def _rank_areas(groups, positives, negatives):
    remaining_negative = negatives
    true_positive = false_positive = 0
    concordance, precision_mass = [], []
    for _, positive, negative in groups:
        remaining_negative -= negative
        concordance.append(positive * (remaining_negative + negative / 2))
        true_positive += positive
        false_positive += negative
        precision_mass.append(positive * true_positive / (true_positive + false_positive))
    return {'roc_auc': _ratio(math.fsum(concordance), positives * negatives),
            'average_precision': _ratio(math.fsum(precision_mass), positives)}


def binary_metrics(labels, scores, threshold=0.5):
    """Evaluate ``score >= threshold``; None means predict no positives.

    ROC-AUC awards half credit to tied positive/negative pairs and is undefined
    without both classes. Average precision is undefined without positives.
    F1 is computed as 2TP/(2TP+FP+FN), so missed positives give F1=0 even if
    precision is undefined. An empty input has no defined rate or area.
    """
    labels, scores = _validated(labels, scores)
    threshold = None if threshold is None else _finite(threshold, 'threshold')
    positives = sum(labels)
    negatives = len(labels) - positives
    tp = fp = 0
    for label, score in zip(labels, scores):
        if threshold is not None and score >= threshold:
            tp += int(label)
            fp += int(not label)
    result = {'n': len(labels), 'positives': positives, 'negatives': negatives,
              'threshold': threshold}
    result.update(_confusion(tp, fp, negatives - fp, positives - tp))
    result.update(_rank_areas(_groups(labels, scores), positives, negatives))
    return result


def select_f1_threshold(labels, scores):
    """Choose a threshold using validation data only, in O(n log n) time.

    Evaluate each complete score-tie boundary. Equal F1 prefers fewer predicted
    positives (the higher threshold). None denotes the all-negative candidate.
    Empty/no-positive validation is explicitly untunable; it returns None with
    a reason, never a purported optimized cutoff. Callers decide how to handle
    this missing validation evidence before evaluating a held-out test set.
    """
    labels, scores = _validated(labels, scores)
    positives = sum(labels)
    if not positives:
        return {'threshold': None, 'reason': 'empty_validation' if not labels else 'no_positive_validation',
                'metrics': binary_metrics(labels, scores, threshold=None)}
    tp = fp = 0
    best_threshold = None
    best_numerator, best_denominator = 0, positives
    for score, positive, negative in _groups(labels, scores):
        tp += positive
        fp += negative
        numerator, denominator = 2 * tp, positives + tp + fp
        # Compare exact integer fractions; do not manufacture ties by rounding.
        if numerator * best_denominator > best_numerator * denominator:
            best_threshold = score
            best_numerator, best_denominator = numerator, denominator
    return {'threshold': best_threshold, 'reason': 'maximum_validation_f1',
            'metrics': binary_metrics(labels, scores, threshold=best_threshold)}


def _ranking(groups):
    before = 0
    for _, positive, negative in groups:
        if not positive:
            before += negative
            continue
        size = positive + negative
        reciprocal_terms = []
        no_hit = 1.0
        for offset in range(1, negative + 2):
            remaining = size - offset + 1
            reciprocal_terms.append(no_hit * positive / remaining / (before + offset))
            no_hit *= (negative - offset + 1) / remaining
        result = {'mrr': math.fsum(reciprocal_terms)}
        for k in (1, 3):
            take = min(size, max(0, k - before))
            no_hit = 1.0
            for offset in range(take):
                no_hit *= max(0, negative - offset) / (size - offset)
            result[f'top{k}'] = 1.0 - no_hit
        return result
    return {'top1': None, 'top3': None, 'mrr': None}


def _mean_defined(values):
    values = [value for value in values if value is not None]
    return _ratio(math.fsum(values), len(values))


def ranking_metrics(trace_ids, labels, scores):
    """Return per-trace metrics and an equally weighted macro mean by trace.

    top1/top3 mean probability of at least one positive in the first k positions;
    mrr is expected reciprocal rank of the first positive. Both integrate over
    uniform random ordering within ties. Traces without positives have undefined
    retrieval metrics and are excluded from those macro means, with counts shown.
    Per-trace AUC is undefined for single-class traces. No pooling across traces
    is used for macro AUC, since unrelated trace score scales may differ.
    """
    labels, scores = _validated(labels, scores)
    trace_ids = list(trace_ids)
    if len(trace_ids) != len(labels):
        raise ValueError('trace_ids and labels must have equal lengths')
    if any(not isinstance(trace, str) or not trace.strip() for trace in trace_ids):
        raise ValueError('trace_ids must be nonempty strings')
    traces = {}
    for trace, label, score in zip(trace_ids, labels, scores):
        traces.setdefault(trace, []).append((label, score))
    per_trace = {}
    names = ('top1', 'top3', 'mrr', 'roc_auc', 'average_precision')
    for trace, rows in sorted(traces.items()):
        trace_labels, trace_scores = zip(*rows)
        positives = sum(trace_labels)
        negatives = len(rows) - positives
        groups = _groups(trace_labels, trace_scores)
        per_trace[trace] = {'n': len(rows), 'positives': positives, 'negatives': negatives,
                            **_ranking(groups), **_rank_areas(groups, positives, negatives)}
    return {'trace_count': len(per_trace), 'per_trace': per_trace,
            'macro': {name: _mean_defined(row[name] for row in per_trace.values()) for name in names},
            'defined_trace_counts': {name: sum(row[name] is not None for row in per_trace.values())
                                     for name in names},
            'tie_policy': 'uniform_random_order_expectation'}


def _quantile(values, probability):
    position = (len(values) - 1) * probability
    low = math.floor(position)
    high = math.ceil(position)
    return values[low] + (values[high] - values[low]) * (position - low)


def _trace_metric_pairs(labels, scores_a, scores_b, group_ids, trace_ids,
                        metric, threshold_a, threshold_b):
    trace_ids = list(trace_ids)
    if len(trace_ids) != len(labels):
        raise ValueError('trace_ids and labels must have equal lengths')
    if any(not isinstance(trace, str) or not trace.strip() for trace in trace_ids):
        raise ValueError('trace_ids must be nonempty strings')
    traces = {}
    for index, trace in enumerate(trace_ids):
        traces.setdefault(trace, []).append(index)
    grouped = {}
    for trace, indices in sorted(traces.items()):
        if len({group_ids[index] for index in indices}) != 1:
            raise ValueError('Every trace must belong to exactly one bootstrap group')
        values = []
        trace_labels = [labels[index] for index in indices]
        for scores, threshold in ((scores_a, threshold_a), (scores_b, threshold_b)):
            trace_scores = [scores[index] for index in indices]
            if metric in ('top1', 'top3', 'mrr'):
                values.append(_ranking(_groups(trace_labels, trace_scores))[metric])
            else:
                values.append(binary_metrics(trace_labels, trace_scores, threshold)[metric])
        grouped.setdefault(group_ids[indices[0]], []).append(values)
    return grouped


def grouped_bootstrap_delta(labels, scores_a, scores_b, group_ids, *, metric='roc_auc',
                            threshold_a=0.5, threshold_b=0.5, samples=1000,
                            confidence=0.95, seed=0, averaging='pooled', trace_ids=None):
    """Paired percentile interval for metric(B) - metric(A), resampling groups.

    Each replicate draws the observed number of incident/task groups with
    replacement. ``averaging='pooled'`` retains every row of each selected group.
    ``averaging='macro_trace'`` requires trace_ids and averages per-trace metrics;
    each repeated draw repeats its traces in that mean. A trace cannot span
    groups. top1/top3/mrr are supported only with macro_trace. Undefined trace
    metrics are excluded separately for each method, and defined counts are
    shown. Freeze thresholds on validation before calling. Undefined replicates
    are counted and excluded; one observed group cannot support an interval.
    """
    labels, scores_a = _validated(labels, scores_a)
    _, scores_b = _validated(labels, scores_b)
    threshold_a = None if threshold_a is None else _finite(threshold_a, 'threshold_a')
    threshold_b = None if threshold_b is None else _finite(threshold_b, 'threshold_b')
    group_ids = list(group_ids)
    if len(group_ids) != len(labels):
        raise ValueError('group_ids and labels must have equal lengths')
    if any(not isinstance(group, str) or not group.strip() for group in group_ids):
        raise ValueError('group_ids must be nonempty strings')
    if averaging not in ('pooled', 'macro_trace'):
        raise ValueError('averaging must be pooled or macro_trace')
    if metric not in ('precision', 'recall', 'f1', 'roc_auc', 'average_precision', 'top1', 'top3', 'mrr'):
        raise ValueError('Unsupported bootstrap metric')
    if averaging == 'pooled' and metric in ('top1', 'top3', 'mrr'):
        raise ValueError('Ranking metrics require macro_trace averaging')
    if averaging == 'macro_trace' and trace_ids is None:
        raise ValueError('macro_trace averaging requires trace_ids')
    if type(samples) is not int or samples < 1:
        raise ValueError('samples must be a positive integer')
    confidence = _finite(confidence, 'confidence')
    if not 0 < confidence < 1:
        raise ValueError('confidence must be strictly between zero and one')
    if type(seed) is not int:
        raise ValueError('seed must be an integer')
    groups = {}
    for index, group in enumerate(group_ids):
        groups.setdefault(group, []).append(index)
    group_rows = [groups[group] for group in sorted(groups)]
    if averaging == 'macro_trace':
        paired = _trace_metric_pairs(labels, scores_a, scores_b, group_ids, trace_ids,
                                    metric, threshold_a, threshold_b)
        group_pairs = [paired[group] for group in sorted(paired)]
        all_pairs = [pair for pairs in group_pairs for pair in pairs]
        a, b = (_mean_defined(pair[method] for pair in all_pairs) for method in (0, 1))
    else:
        a = binary_metrics(labels, scores_a, threshold_a)[metric]
        b = binary_metrics(labels, scores_b, threshold_b)[metric]
    delta = None if a is None or b is None else b - a
    result = {'metric': metric, 'difference': 'b_minus_a', 'estimate': delta,
              'averaging': averaging, 'point_a': a, 'point_b': b,
              'group_count': len(groups), 'confidence': confidence, 'seed': seed,
              'requested_samples': samples, 'valid_samples': 0, 'undefined_samples': 0,
              'lower': None, 'upper': None, 'reason': None}
    if averaging == 'macro_trace':
        result['trace_count'] = len(all_pairs)
        result['defined_traces_a'] = sum(pair[0] is not None for pair in all_pairs)
        result['defined_traces_b'] = sum(pair[1] is not None for pair in all_pairs)
    if delta is None or len(groups) < 2:
        result['reason'] = 'undefined_point_estimate' if delta is None else 'fewer_than_two_groups'
        return result
    rng = random.Random(seed)
    differences = []
    for _ in range(samples):
        if averaging == 'macro_trace':
            pairs = [pair for _ in group_pairs for pair in rng.choice(group_pairs)]
            sample_a, sample_b = (_mean_defined(pair[method] for pair in pairs) for method in (0, 1))
        else:
            indices = [index for _ in group_rows for index in rng.choice(group_rows)]
            sample_labels = [labels[index] for index in indices]
            sample_a = binary_metrics(sample_labels, [scores_a[index] for index in indices], threshold_a)[metric]
            sample_b = binary_metrics(sample_labels, [scores_b[index] for index in indices], threshold_b)[metric]
        if sample_a is not None and sample_b is not None:
            differences.append(sample_b - sample_a)
    result['valid_samples'] = len(differences)
    result['undefined_samples'] = samples - len(differences)
    if len(differences) < 2:
        result['reason'] = 'fewer_than_two_defined_replicates'
        return result
    differences.sort()
    tail = (1 - confidence) / 2
    result['lower'] = _quantile(differences, tail)
    result['upper'] = _quantile(differences, 1 - tail)
    result['reason'] = 'paired_group_percentile'
    return result
